import asyncio
import os
from collections.abc import AsyncGenerator
from urllib.parse import urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.database import get_db
from app.core.rate_limit import limiter as _auth_rate_limiter
from app.main import app

_RATE_LIMITER_AVAILABLE = True

TEST_DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires",
)


def _database_name(database_url: str) -> str:
    return urlparse(database_url.replace("+asyncpg", "")).path.lstrip("/")


def _assert_safe_test_database(database_url: str) -> None:
    db_name = _database_name(database_url)
    if os.getenv("DIGIRES_ALLOW_DESTRUCTIVE_TEST_DB") == "1":
        return
    if "test" in db_name.lower():
        return
    raise RuntimeError(
        "Refusing to run destructive backend tests against non-test database "
        f"'{db_name}'. Set DATABASE_URL to a dedicated test database, or set "
        "DIGIRES_ALLOW_DESTRUCTIVE_TEST_DB=1 if this database may be truncated."
    )


_assert_safe_test_database(TEST_DATABASE_URL)

# NullPool: each operation gets its own connection — no stale state between tests
test_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
TestSession = async_sessionmaker(test_engine, expire_on_commit=False)

_CLEAN_SQL = text(
    "TRUNCATE TABLE users, environments, environment_runs, buildings, "
    "assets, scenarios, "
    "strategies, simulations, workspaces, workspace_members, workspace_invites, "
    'datasets, "references", shap_explanations, counterfactuals, ai_decisions, '
    "algorithm_metadata, algorithm_comparisons, building_timeseries, "
    "config_parameters, experiment_schedules, experiments, forecast_actuals, "
    "forecast_tasks, "
    "lecs, notifications, "
    "agent_conversations, agent_messages, agent_inputs, agent_plans, "
    "agent_runs, agent_events, specialist_tasks, agent_session_entries, "
    "explanation_artifacts, explanation_blocks, counterfactual_proposals, "
    "counterfactual_runs, personal_access_tokens, webhook_subscriptions, "
    "webhook_deliveries CASCADE"
)


@pytest.fixture(autouse=True)
async def clean_db() -> AsyncGenerator[None, None]:
    """Truncate tables before+after each test and reset rate limits."""
    # Truncate BEFORE test to guarantee clean state even if previous teardown failed
    async with test_engine.begin() as conn:
        await conn.execute(_CLEAN_SQL)
    if _RATE_LIMITER_AVAILABLE and _auth_rate_limiter is not None:
        _auth_rate_limiter.reset()
    yield
    async with test_engine.begin() as conn:
        await conn.execute(_CLEAN_SQL)
    if _RATE_LIMITER_AVAILABLE and _auth_rate_limiter is not None:
        _auth_rate_limiter.reset()


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """Each request gets its own fresh session — matches production behaviour."""

    async def override_get_db() -> AsyncGenerator:  # type: ignore[return]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
async def auth_client() -> AsyncGenerator[AsyncClient, None]:
    """An independent AsyncClient pre-authenticated with a freshly registered test user.

    Creates its own DB-session override so it does not share state with the plain
    ``client`` fixture.  Tests that need both an unauthenticated client *and* an
    environment owned by a different user should use this fixture for setup and
    build their own unauthenticated client.
    """

    async def override_get_db() -> AsyncGenerator:  # type: ignore[return]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        import uuid

        unique_id = uuid.uuid4().hex[:8]
        resp = await c.post(
            "/api/v1/auth/register",
            json={
                "email": f"upload-test-{unique_id}@example.com",
                "password": "testpassword123",
                "name": "Upload Test User",
            },
        )
        assert resp.status_code == 201, f"Registration failed: {resp.text}"
        c.headers.update({"Authorization": f"Bearer {resp.json()['access_token']}"})
        c._test_user_email = f"upload-test-{unique_id}@example.com"  # type: ignore[attr-defined]
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
async def db() -> AsyncGenerator:
    """Provide a database session for tests that need direct DB access."""
    async with TestSession() as session:
        yield session
        await session.rollback()


@pytest.fixture
async def environment_id(auth_client: AsyncClient) -> int:
    """ID of a freshly created BUILDING environment owned by the auth_client user."""
    resp = await auth_client.post(
        "/api/v1/environments",
        json={
            "name": "Upload Test Env",
            "environment_type": "BUILDING",
            "country": "NL",
        },
    )
    assert resp.status_code == 201, f"Environment creation failed: {resp.text}"
    return int(resp.json()["id"])


@pytest.fixture
async def auth_headers(auth_client: AsyncClient) -> dict[str, str]:
    """Extract authorization headers from authenticated client."""
    return {"Authorization": auth_client.headers["Authorization"]}


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Re-seed demo users after every test run — tests TRUNCATE users table."""
    from app.seed import seed  # local import avoids circular issues at collection time

    asyncio.run(seed())
