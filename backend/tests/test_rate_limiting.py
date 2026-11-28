"""Tests for API rate limiting configuration and behaviour."""

from httpx import AsyncClient
from slowapi.errors import RateLimitExceeded

from app.core.rate_limit import limiter
from app.main import app


def test_limiter_attached_to_app_state() -> None:
    """Rate limiter must be on app.state for SlowAPI to intercept requests."""
    assert hasattr(app.state, "limiter"), "app.state.limiter is not set"
    assert app.state.limiter is limiter, (
        "app.state.limiter is not the shared limiter from core.rate_limit"
    )


def test_rate_limit_exceeded_handler_registered() -> None:
    """A 429 handler must be present — without it SlowAPI raises a 500."""
    assert RateLimitExceeded in app.exception_handlers, (
        "No handler registered for RateLimitExceeded; "
        "exceeded limits would return 500 instead of 429"
    )


async def test_health_endpoint_returns_200_under_normal_load(
    client: AsyncClient,
) -> None:
    """Health endpoint should respond 200 for traffic well under 200/min."""
    for _ in range(5):
        resp = await client.get("/health")
        assert resp.status_code == 200


async def test_login_returns_429_after_limit_exceeded(client: AsyncClient) -> None:
    """Auth /login must return 429 once the 10/minute per-IP limit is exhausted."""
    limiter.reset()
    payload = {"email": "nonexistent@example.com", "password": "wrongpassword"}

    # First 10 attempts: rate limit not yet exceeded — expect 401 (bad creds)
    for _ in range(10):
        resp = await client.post("/api/v1/auth/login", json=payload)
        assert resp.status_code in (401, 422), (
            f"Expected 401 or 422 before limit, got {resp.status_code}"
        )

    # 11th attempt: rate limit exceeded — must be 429
    resp = await client.post("/api/v1/auth/login", json=payload)
    assert resp.status_code == 429, (
        f"Expected 429 after exceeding 10/minute login limit, got {resp.status_code}"
    )
