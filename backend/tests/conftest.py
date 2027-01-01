import asyncio
import os
from collections.abc import AsyncGenerator
from urllib.parse import urlparse

import bcrypt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.core.database import Base, get_db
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


async def wait_until_blocking(db: AsyncSession) -> None:
    """Return once another session waits for a lock that ``db`` holds."""
    waiting = text(
        "SELECT EXISTS (SELECT FROM pg_locks "
        "WHERE pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
    )
    async with asyncio.timeout(10):
        while not await db.scalar(waiting):
            await asyncio.sleep(0.01)


def _build_clean_sql() -> TextClause:
    table_names = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    return text(f"TRUNCATE TABLE {table_names} CASCADE")


_CLEAN_SQL = _build_clean_sql()

_DB_FIXTURE_NAMES = frozenset(
    {"db", "client", "auth_client", "auth_headers", "environment_id"}
)

_db_was_used = False


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Auto-mark tests requesting any PostgreSQL fixture with ``@pytest.mark.db``."""
    for item in items:
        if item.get_closest_marker("db") is not None:
            continue
        fixturenames = getattr(item, "fixturenames", ())
        if any(name in _DB_FIXTURE_NAMES for name in fixturenames):
            item.add_marker(pytest.mark.db)


@pytest.fixture(autouse=True)
def _fast_bcrypt_for_tests(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use minimal bcrypt rounds (4) in tests unless marked ``real_bcrypt``."""
    if request.node.get_closest_marker("real_bcrypt") is not None:
        return
    orig_gensalt = bcrypt.gensalt

    def _fast_gensalt(rounds: int = 4, prefix: bytes = b"2b") -> bytes:
        return orig_gensalt(rounds=rounds, prefix=prefix)

    monkeypatch.setattr(bcrypt, "gensalt", _fast_gensalt)


@pytest.fixture
async def _clean_db_async() -> AsyncGenerator[None, None]:
    """Truncate tables once before a DB test and reset in-memory rate limits."""
    global _db_was_used
    _db_was_used = True
    # Single pre-test TRUNCATE guarantees clean state even if a prior teardown failed.
    async with test_engine.begin() as conn:
        await conn.execute(_CLEAN_SQL)
    if _RATE_LIMITER_AVAILABLE and _auth_rate_limiter is not None:
        _auth_rate_limiter.reset()
    yield
    if _RATE_LIMITER_AVAILABLE and _auth_rate_limiter is not None:
        _auth_rate_limiter.reset()


@pytest.fixture(autouse=True)
def clean_db(request: pytest.FixtureRequest) -> None:
    """Opt-in DB cleanup triggered only for ``@pytest.mark.db`` tests.

    Keeping the autouse wrapper synchronous ensures non-DB tests incur zero
    PostgreSQL round-trips and zero asyncio event-loop setup/teardown overhead.
    """
    if request.node.get_closest_marker("db") is None:
        return
    request.getfixturevalue("_clean_db_async")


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
    """Truncate leftovers and re-seed demo users once after any DB test session."""
    if not _db_was_used:
        return
    from app.seed import seed  # local import avoids circular issues at collection time

    async def _reset_and_seed() -> None:
        async with test_engine.begin() as conn:
            await conn.execute(_CLEAN_SQL)
        await seed()

    asyncio.run(_reset_and_seed())
