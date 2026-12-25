"""Unit tests for backend/app/core/{config,database,deps,constants}.py."""

from __future__ import annotations

import secrets
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.core import constants, database, deps
from app.core.config import Settings
from app.models.enums import Role, WorkspaceRole

_STRONG_PROD_SECRET = "A9$kL2#mP7!qR4^wZ8&xB5*cV1@nT6%y"
_PROD_DB_URL = "postgresql+asyncpg://prod_user:S3curePass99@db.internal:5432/ezcross"


def _make_settings(**overrides: Any) -> Settings:
    settings_cls: Any = Settings
    result: Settings = settings_cls(_env_file=None, **overrides)
    return result


def _make_prod_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "ENVIRONMENT": "production",
        "DATABASE_URL": _PROD_DB_URL,
        "SECRET_KEY": _STRONG_PROD_SECRET,
        "CORS_ORIGINS": ["https://app.digires.eu"],
        "DEBUG": False,
    }
    base.update(overrides)
    return _make_settings(**base)


# ---------------------------------------------------------------------------
# constants.py
# ---------------------------------------------------------------------------


def test_core_constants_invariants() -> None:
    assert constants.HOURS_PER_YEAR == 8760
    assert constants.NON_DEV_ENVIRONMENTS.issubset(constants.VALID_ENVIRONMENTS)
    assert 1 <= constants.DEFAULT_DB_POOL_SIZE <= constants.MAX_DB_POOL_SIZE
    assert 0 <= constants.DEFAULT_DB_MAX_OVERFLOW <= constants.MAX_DB_MAX_OVERFLOW
    assert (
        0
        < constants.DEFAULT_DB_POOL_TIMEOUT_SECONDS
        <= constants.MAX_DB_POOL_TIMEOUT_SECONDS
    )
    assert (
        1
        <= constants.DEFAULT_DB_POOL_RECYCLE_SECONDS
        <= constants.MAX_DB_POOL_RECYCLE_SECONDS
    )
    assert (
        constants.MIN_ACCESS_TOKEN_EXPIRE_HOURS
        <= 24
        <= constants.MAX_ACCESS_TOKEN_EXPIRE_HOURS
    )
    assert (
        1
        <= constants.DEFAULT_RATE_LIMIT_PER_MINUTE
        <= constants.MAX_RATE_LIMIT_PER_MINUTE
    )


# ---------------------------------------------------------------------------
# config.py — defaults, env vars, URLs, and CORS
# ---------------------------------------------------------------------------


def test_settings_dev_defaults_boot_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "ENVIRONMENT",
        "DATABASE_URL",
        "SECRET_KEY",
        "CORS_ORIGINS",
        "DEBUG",
        "REDIS_URL",
    ):
        monkeypatch.delenv(var, raising=False)

    cfg = _make_settings()
    assert cfg.ENVIRONMENT == "development"
    assert cfg.is_production is False
    assert cfg.is_non_dev is False
    assert cfg.DATABASE_URL == constants.DEFAULT_DEV_DATABASE_URL
    assert cfg.SECRET_KEY == constants.DEFAULT_DEV_SECRET_KEY
    assert cfg.ACCESS_TOKEN_EXPIRE_HOURS == 24
    assert cfg.DB_POOL_SIZE == constants.DEFAULT_DB_POOL_SIZE
    assert cfg.DB_MAX_OVERFLOW == constants.DEFAULT_DB_MAX_OVERFLOW
    assert cfg.DB_POOL_TIMEOUT_SECONDS == constants.DEFAULT_DB_POOL_TIMEOUT_SECONDS
    assert cfg.DB_POOL_RECYCLE_SECONDS == constants.DEFAULT_DB_POOL_RECYCLE_SECONDS
    assert cfg.RATE_LIMIT_PER_MINUTE == constants.DEFAULT_RATE_LIMIT_PER_MINUTE
    assert cfg.CORS_ORIGINS == ["http://localhost:3000"]
    assert cfg.CORS_ALLOW_CREDENTIALS is True
    assert cfg.LOG_LEVEL == "info"
    assert cfg.AGENT_PROVIDER == "disabled"


def test_settings_ci_style_env_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    ci_secret = secrets.token_hex(32)
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+asyncpg://digires@localhost:5432/digires_test"
    )
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("SECRET_KEY", ci_secret)
    monkeypatch.setenv("ENVIRONMENT", " TEST ")
    monkeypatch.setenv("LOG_LEVEL", " WARNING ")
    monkeypatch.setenv("AGENT_PROVIDER", " FAKE ")
    monkeypatch.setenv("DB_POOL_SIZE", "12")
    monkeypatch.setenv("DB_POOL_TIMEOUT_SECONDS", "15.5")
    monkeypatch.setenv(
        "CORS_ORIGINS", " http://localhost:3000/ , , https://preview.digires.eu/ "
    )

    cfg = _make_settings()
    assert cfg.ENVIRONMENT == "test"
    assert cfg.is_non_dev is False
    assert cfg.LOG_LEVEL == "warning"
    assert cfg.AGENT_PROVIDER == "fake"
    assert cfg.DB_POOL_SIZE == 12
    assert cfg.DB_POOL_TIMEOUT_SECONDS == 15.5
    assert cfg.CORS_ORIGINS == ["http://localhost:3000", "https://preview.digires.eu"]


def test_settings_rejects_invalid_enum_strings() -> None:
    with pytest.raises(ValidationError, match="ENVIRONMENT"):
        _make_settings(ENVIRONMENT="qa")
    with pytest.raises(ValidationError, match="LOG_LEVEL"):
        _make_settings(LOG_LEVEL="verbose")
    with pytest.raises(ValidationError, match="AGENT_PROVIDER"):
        _make_settings(AGENT_PROVIDER="anthropic")


@pytest.mark.parametrize(
    ("raw_origins", "expected"),
    [
        (
            [" http://localhost:3000/ ", "", "  ", "http://localhost:3000"],
            ["http://localhost:3000"],
        ),
        (
            '["http://localhost:3000", "https://app.digires.eu/"]',
            ["http://localhost:3000", "https://app.digires.eu"],
        ),
        (
            "http://localhost:3000, , https://app.digires.eu",
            ["http://localhost:3000", "https://app.digires.eu"],
        ),
        ("   ", []),
        (["http://[::1]:3000/"], ["http://[::1]:3000"]),
        (["*"], ["*"]),
    ],
)
def test_cors_origins_safe_parsing(raw_origins: Any, expected: list[str]) -> None:
    cfg = _make_settings(CORS_ORIGINS=raw_origins)
    assert cfg.CORS_ORIGINS == expected


@pytest.mark.parametrize(
    "bad_origins",
    [
        ["ftp://example.com"],
        ["not-a-url"],
        ["http://:3000"],
        ["http://localhost:99999"],
        ["https://app.digires.eu/api"],
        ["https://app.digires.eu?foo=bar"],
        ["https://app.digires.eu#frag"],
        ["http://localhost:3000\r\nX-Injected: 1"],
        ["http://local host:3000"],
        '["unterminated',
        '{"not": "a list"}',
        "[123]",
        [123],
        42,
    ],
)
def test_cors_origins_rejects_malformed_inputs(bad_origins: Any) -> None:
    with pytest.raises(ValidationError):
        _make_settings(CORS_ORIGINS=bad_origins)


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "${DATABASE_URL}",
        "postgresql://user:pass@localhost:5432/db",
        "sqlite+aiosqlite:///tmp/test.db",
        "postgresql+asyncpg://",
        "postgresql+asyncpg://user:pass@localhost:5432/",
        "postgresql+asyncpg://user:pass@localhost:99999/db",
    ],
)
def test_database_url_validation(bad_url: str) -> None:
    with pytest.raises(ValidationError):
        _make_settings(DATABASE_URL=bad_url)


@pytest.mark.parametrize(
    "good_redis_url",
    [
        "redis://localhost:6379/0",
        "rediss://:secret@redis.internal:6380/1",
        "unix:///var/run/redis/redis.sock",
    ],
)
def test_redis_url_valid_schemes(good_redis_url: str) -> None:
    cfg = _make_settings(REDIS_URL=good_redis_url)
    assert cfg.REDIS_URL == good_redis_url


@pytest.mark.parametrize(
    "bad_redis_url",
    [
        "",
        "${REDIS_URL}",
        "http://localhost:6379/0",
        "redis://",
        "redis://localhost:99999/0",
        "unix://",
    ],
)
def test_redis_url_rejects_invalid_values(bad_redis_url: str) -> None:
    with pytest.raises(ValidationError):
        _make_settings(REDIS_URL=bad_redis_url)


def test_http_url_settings_validation() -> None:
    assert _make_settings(IOE_BASE_URL="   ").IOE_BASE_URL is None
    assert (
        _make_settings(IOE_BASE_URL="https://ioe.digires.eu").IOE_BASE_URL
        == "https://ioe.digires.eu"
    )
    with pytest.raises(ValidationError, match="IOE_BASE_URL"):
        _make_settings(IOE_BASE_URL="ftp://ioe.digires.eu")
    with pytest.raises(ValidationError, match="OPENAI_BASE_URL"):
        _make_settings(OPENAI_BASE_URL="${OPENAI_BASE_URL}")
    with pytest.raises(ValidationError, match="OPEN_METEO_FORECAST_URL"):
        _make_settings(OPEN_METEO_FORECAST_URL="https://api.open-meteo.com:99999/v1")
    with pytest.raises(ValidationError, match="OPEN_METEO_ARCHIVE_URL"):
        _make_settings(OPEN_METEO_ARCHIVE_URL="not-a-url")


# ---------------------------------------------------------------------------
# config.py — production / staging fail-closed invariants
# ---------------------------------------------------------------------------


def test_production_valid_settings_pass() -> None:
    cfg = _make_prod_settings()
    assert cfg.is_production is True
    assert cfg.is_non_dev is True


@pytest.mark.parametrize("env_name", ["production", "staging"])
@pytest.mark.parametrize(
    "weak_secret",
    [
        constants.DEFAULT_DEV_SECRET_KEY,
        "test-secret-key-do-not-use-in-production",
        "CHANGE_ME_generate_with_secrets_token_hex_32",
        "generate-with-python-c-import-secrets-secrets.token_hex-32",
        "x" * 32,
        "01" * 20,
        "my-changeme-key-that-is-over-thirty-two-chars",
    ],
)
def test_non_dev_rejects_weak_or_default_secret_key(
    env_name: str, weak_secret: str
) -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        _make_prod_settings(ENVIRONMENT=env_name, SECRET_KEY=weak_secret)


@pytest.mark.parametrize(
    "always_bad_secret",
    [
        "",
        "changeme",
        "placeholder",
        "short-key",
        " " + _STRONG_PROD_SECRET,
        _STRONG_PROD_SECRET + " ",
    ],
)
def test_all_environments_reject_short_blank_or_padded_secret(
    always_bad_secret: str,
) -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        _make_settings(SECRET_KEY=always_bad_secret)


@pytest.mark.parametrize("env_name", ["production", "staging"])
def test_non_dev_rejects_default_or_placeholder_database_url(env_name: str) -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        _make_prod_settings(
            ENVIRONMENT=env_name, DATABASE_URL=constants.DEFAULT_DEV_DATABASE_URL
        )
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        _make_prod_settings(
            ENVIRONMENT=env_name,
            DATABASE_URL="postgresql+asyncpg://digires:CHANGE_ME@db:5432/prod",
        )


@pytest.mark.parametrize("env_name", ["production", "staging"])
def test_non_dev_rejects_wildcard_cors_with_credentials(env_name: str) -> None:
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        _make_prod_settings(
            ENVIRONMENT=env_name,
            CORS_ORIGINS=["*"],
            CORS_ALLOW_CREDENTIALS=True,
        )
    # Without credentials, explicit wildcard is permitted by CORS spec
    cfg = _make_prod_settings(
        ENVIRONMENT=env_name,
        CORS_ORIGINS=["*"],
        CORS_ALLOW_CREDENTIALS=False,
    )
    assert cfg.CORS_ORIGINS == ["*"]


def test_production_rejects_debug_true() -> None:
    with pytest.raises(ValidationError, match="DEBUG"):
        _make_prod_settings(DEBUG=True)
    assert _make_settings(ENVIRONMENT="development", DEBUG=True).DEBUG is True


# ---------------------------------------------------------------------------
# config.py — strict numeric bounds (reject bools, NaN, Inf, negatives)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "valid_min", "valid_max"),
    [
        ("DB_POOL_SIZE", 1, constants.MAX_DB_POOL_SIZE),
        ("DB_MAX_OVERFLOW", 0, constants.MAX_DB_MAX_OVERFLOW),
        ("DB_POOL_RECYCLE_SECONDS", 1, constants.MAX_DB_POOL_RECYCLE_SECONDS),
        (
            "ACCESS_TOKEN_EXPIRE_HOURS",
            constants.MIN_ACCESS_TOKEN_EXPIRE_HOURS,
            constants.MAX_ACCESS_TOKEN_EXPIRE_HOURS,
        ),
        ("RATE_LIMIT_PER_MINUTE", 1, constants.MAX_RATE_LIMIT_PER_MINUTE),
        ("AGENT_MAX_RETRIES", 0, constants.MAX_AGENT_RETRIES),
    ],
)
def test_int_setting_bounds_and_strict_types(
    field: str, valid_min: int, valid_max: int
) -> None:
    assert getattr(_make_settings(**{field: valid_min}), field) == valid_min
    assert getattr(_make_settings(**{field: valid_max}), field) == valid_max
    assert getattr(_make_settings(**{field: str(valid_min)}), field) == valid_min

    bad_values: list[Any] = [
        True,
        False,
        valid_min - 1,
        valid_max + 1,
        -10,
        1.5,
        2.0,
        float("nan"),
        float("inf"),
        float("-inf"),
        "",
        "abc",
    ]
    for bad in bad_values:
        with pytest.raises(ValidationError):
            _make_settings(**{field: bad})


@pytest.mark.parametrize(
    ("field", "max_value"),
    [
        ("DB_POOL_TIMEOUT_SECONDS", constants.MAX_DB_POOL_TIMEOUT_SECONDS),
        ("AGENT_TIMEOUT_SECONDS", constants.MAX_HTTP_TIMEOUT_SECONDS),
        ("OPEN_METEO_TIMEOUT_SECONDS", constants.MAX_HTTP_TIMEOUT_SECONDS),
    ],
)
def test_float_setting_bounds_and_strict_types(field: str, max_value: float) -> None:
    assert getattr(_make_settings(**{field: 0.5}), field) == 0.5
    assert getattr(_make_settings(**{field: max_value}), field) == max_value
    assert getattr(_make_settings(**{field: "12.5"}), field) == 12.5

    bad_values: list[Any] = [
        True,
        False,
        0,
        0.0,
        -1.0,
        max_value + 0.1,
        float("nan"),
        float("inf"),
        float("-inf"),
        "nan",
        "inf",
        "-inf",
        "",
        "not-a-number",
    ]
    for bad in bad_values:
        with pytest.raises(ValidationError):
            _make_settings(**{field: bad})


# ---------------------------------------------------------------------------
# database.py — engine builder, pool validation, dispose, and get_db lifecycle
# ---------------------------------------------------------------------------


def test_build_async_engine_applies_validated_pool_settings() -> None:
    cfg = _make_settings(
        DB_POOL_SIZE=7,
        DB_MAX_OVERFLOW=13,
        DB_POOL_TIMEOUT_SECONDS=12.5,
        DB_POOL_RECYCLE_SECONDS=900,
    )
    eng = database.build_async_engine(cfg)
    pool_obj: Any = eng.pool
    assert pool_obj.size() == 7
    assert pool_obj._max_overflow == 13
    assert pool_obj._timeout == 12.5
    assert pool_obj._recycle == 900
    assert pool_obj._pre_ping is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {
            "pool_size": True,
            "max_overflow": 5,
            "pool_timeout": 10.0,
            "pool_recycle": 60,
        },
        {"pool_size": 0, "max_overflow": 5, "pool_timeout": 10.0, "pool_recycle": 60},
        {"pool_size": 5, "max_overflow": -1, "pool_timeout": 10.0, "pool_recycle": 60},
        {
            "pool_size": 5,
            "max_overflow": 5,
            "pool_timeout": float("nan"),
            "pool_recycle": 60,
        },
        {
            "pool_size": 5,
            "max_overflow": 5,
            "pool_timeout": float("inf"),
            "pool_recycle": 60,
        },
        {"pool_size": 5, "max_overflow": 5, "pool_timeout": 10.0, "pool_recycle": 0},
    ],
)
def test_validate_pool_config_rejects_invalid_values(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        database._validate_pool_config(**kwargs)


async def test_dispose_engine_calls_target_dispose() -> None:
    fake_engine = MagicMock()
    fake_engine.dispose = AsyncMock()
    await database.dispose_engine(fake_engine)
    fake_engine.dispose.assert_awaited_once()


class _FakeSession:
    def __init__(
        self,
        *,
        in_tx: bool = True,
        commit_exc: Exception | None = None,
        rollback_exc: Exception | None = None,
        close_exc: Exception | None = None,
    ) -> None:
        self._in_tx = in_tx
        self.commit = AsyncMock(side_effect=commit_exc)
        self.rollback = AsyncMock(side_effect=rollback_exc)
        self.close = AsyncMock(side_effect=close_exc)

    def in_transaction(self) -> bool:
        return self._in_tx


async def test_get_db_commits_and_closes_when_transaction_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeSession(in_tx=True)
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: fake)

    async for session in database.get_db():
        assert cast(object, session) is fake

    fake.commit.assert_awaited_once()
    fake.rollback.assert_not_awaited()
    fake.close.assert_awaited_once()


async def test_get_db_skips_commit_when_not_in_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeSession(in_tx=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: fake)

    async for session in database.get_db():
        assert cast(object, session) is fake

    fake.commit.assert_not_awaited()
    fake.rollback.assert_not_awaited()
    fake.close.assert_awaited_once()


async def test_get_db_rolls_back_and_closes_on_handler_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeSession(in_tx=True)
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: fake)

    gen = database.get_db()
    yielded = await anext(gen)
    assert cast(object, yielded) is fake
    with pytest.raises(RuntimeError, match="handler boom"):
        await gen.athrow(RuntimeError("handler boom"))

    fake.commit.assert_not_awaited()
    fake.rollback.assert_awaited_once()
    fake.close.assert_awaited_once()


async def test_get_db_rolls_back_and_closes_on_commit_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeSession(in_tx=True, commit_exc=RuntimeError("commit failed"))
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: fake)

    with pytest.raises(RuntimeError, match="commit failed"):
        async for _session in database.get_db():
            pass

    fake.commit.assert_awaited_once()
    fake.rollback.assert_awaited_once()
    fake.close.assert_awaited_once()


async def test_get_db_preserves_original_error_when_rollback_and_close_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeSession(
        in_tx=True,
        rollback_exc=RuntimeError("rollback boom"),
        close_exc=RuntimeError("close boom"),
    )
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: fake)

    gen = database.get_db()
    await anext(gen)
    with pytest.raises(ValueError, match="primary failure"):
        await gen.athrow(ValueError("primary failure"))

    fake.rollback.assert_awaited_once()
    fake.close.assert_awaited_once()


async def test_get_db_surfaces_close_error_on_clean_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeSession(in_tx=False, close_exc=RuntimeError("close failed"))
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: fake)

    with pytest.raises(RuntimeError, match="close failed"):
        async for _session in database.get_db():
            pass

    fake.close.assert_awaited_once()


async def test_get_db_early_aclose_rolls_back_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeSession(in_tx=True)
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: fake)

    gen = database.get_db()
    yielded = await anext(gen)
    assert cast(object, yielded) is fake
    await gen.aclose()

    fake.commit.assert_not_awaited()
    fake.rollback.assert_awaited_once()
    fake.close.assert_awaited_once()


# ---------------------------------------------------------------------------
# deps.py — auth, optional user, admin, and workspace guards
# ---------------------------------------------------------------------------


def _scalar_result(value: Any) -> MagicMock:
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


_GET = Request({"type": "http", "method": "GET", "headers": []})


def _make_db_mock(*results: Any) -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(r) for r in results])
    return db


async def test_get_current_user_success(monkeypatch: pytest.MonkeyPatch) -> None:
    user: Any = SimpleNamespace(id=42, role=Role.PROSUMER)
    db = _make_db_mock(user)
    monkeypatch.setattr(
        deps, "verify_token", lambda token: "42" if token == "tok" else None
    )

    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok")
    resolved = await deps.get_current_user(request=_GET, credentials=creds, db=db)
    assert cast(object, resolved) is user
    db.execute.assert_awaited_once()


async def test_get_current_user_rejects_missing_or_wrong_scheme_or_blank_token() -> (
    None
):
    db = AsyncMock()

    with pytest.raises(HTTPException) as missing_exc:
        await deps.get_current_user(request=_GET, credentials=cast(Any, None), db=db)
    assert missing_exc.value.status_code == 401
    assert missing_exc.value.headers == {"WWW-Authenticate": "Bearer"}

    basic_creds = HTTPAuthorizationCredentials(scheme="Basic", credentials="abc")
    with pytest.raises(HTTPException) as scheme_exc:
        await deps.get_current_user(request=_GET, credentials=basic_creds, db=db)
    assert scheme_exc.value.status_code == 401
    assert "scheme" in str(scheme_exc.value.detail).lower()

    blank_creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="   ")
    with pytest.raises(HTTPException) as blank_exc:
        await deps.get_current_user(request=_GET, credentials=blank_creds, db=db)
    assert blank_exc.value.status_code == 401
    db.execute.assert_not_awaited()


@pytest.mark.parametrize(
    "bad_subject",
    [None, "", "abc", "0", "-5", "1.5", " 42 ", "+42", "1_000", "٢"],
)
async def test_get_current_user_rejects_invalid_token_subjects_without_db_hit(
    monkeypatch: pytest.MonkeyPatch, bad_subject: str | None
) -> None:
    db = AsyncMock()
    monkeypatch.setattr(deps, "verify_token", lambda _token: bad_subject)
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="valid-jwt")

    with pytest.raises(HTTPException) as exc_info:
        await deps.get_current_user(request=_GET, credentials=creds, db=db)

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Invalid token"
    db.execute.assert_not_awaited()


async def test_get_current_user_rejects_unknown_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _make_db_mock(None)
    monkeypatch.setattr(deps, "verify_token", lambda _token: "99")
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="valid-jwt")

    with pytest.raises(HTTPException) as exc_info:
        await deps.get_current_user(request=_GET, credentials=creds, db=db)

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "User not found"


async def test_get_optional_current_user_handles_none_valid_and_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = AsyncMock()
    assert (
        await deps.get_optional_current_user(request=_GET, credentials=None, db=db)
        is None
    )
    db.execute.assert_not_awaited()

    user: Any = SimpleNamespace(id=7, role=Role.OPERATOR)
    valid_db = _make_db_mock(user)
    monkeypatch.setattr(
        deps, "verify_token", lambda tok: "7" if tok == "good" else None
    )

    valid_creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="good")
    assert (
        cast(
            object,
            await deps.get_optional_current_user(
                request=_GET, credentials=valid_creds, db=valid_db
            ),
        )
        is user
    )

    bad_creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="bad")
    with pytest.raises(HTTPException) as exc_info:
        await deps.get_optional_current_user(request=_GET, credentials=bad_creds, db=db)
    assert exc_info.value.status_code == 401


async def test_require_admin_allows_only_admin_role() -> None:
    admin: Any = SimpleNamespace(id=1, role=Role.ADMIN)
    assert cast(object, await deps.require_admin(current_user=admin)) is admin

    for role in (Role.PROSUMER, Role.AGGREGATOR, Role.OPERATOR):
        non_admin: Any = SimpleNamespace(id=2, role=role)
        with pytest.raises(HTTPException) as exc_info:
            await deps.require_admin(current_user=non_admin)
        assert exc_info.value.status_code == 403


async def test_get_current_workspace_guards_and_success() -> None:
    user: Any = SimpleNamespace(id=10, role=Role.PROSUMER)
    db = AsyncMock()

    with pytest.raises(HTTPException) as missing_exc:
        await deps.get_current_workspace(x_workspace_id=None, current_user=user, db=db)
    assert missing_exc.value.status_code == 400

    for invalid_id in (0, -3, True, False):
        with pytest.raises(HTTPException) as invalid_exc:
            await deps.get_current_workspace(
                x_workspace_id=invalid_id, current_user=user, db=db
            )
        assert invalid_exc.value.status_code == 400
    db.execute.assert_not_awaited()

    not_found_db = _make_db_mock(None)
    with pytest.raises(HTTPException) as not_found_exc:
        await deps.get_current_workspace(
            x_workspace_id=5, current_user=user, db=not_found_db
        )
    assert not_found_exc.value.status_code == 404

    workspace: Any = SimpleNamespace(id=5, name="Lab")
    non_member_db = _make_db_mock(workspace, None)
    with pytest.raises(HTTPException) as forbidden_exc:
        await deps.get_current_workspace(
            x_workspace_id=5, current_user=user, db=non_member_db
        )
    assert forbidden_exc.value.status_code == 403

    member: Any = SimpleNamespace(workspace_id=5, user_id=10, role=WorkspaceRole.MEMBER)
    ok_db = _make_db_mock(workspace, member)
    got_ws, got_member = await deps.get_current_workspace(
        x_workspace_id=5, current_user=user, db=ok_db
    )
    assert cast(object, got_ws) is workspace
    assert cast(object, got_member) is member


async def test_require_workspace_admin_allows_owner_and_admin_only() -> None:
    ws: Any = SimpleNamespace(id=5)
    for allowed_role in (WorkspaceRole.OWNER, WorkspaceRole.ADMIN):
        member: Any = SimpleNamespace(role=allowed_role)
        result = await deps.require_workspace_admin(workspace_and_member=(ws, member))
        assert cast(object, result[0]) is ws
        assert cast(object, result[1]) is member

    for denied_role in (WorkspaceRole.MEMBER, WorkspaceRole.VIEWER):
        member = SimpleNamespace(role=denied_role)
        with pytest.raises(HTTPException) as exc_info:
            await deps.require_workspace_admin(workspace_and_member=(ws, member))
        assert exc_info.value.status_code == 403


async def test_fastapi_dependency_wiring_smoke(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify FastAPI resolves Depends signatures for all deps.py guards."""
    admin_user = SimpleNamespace(id=1, role=Role.ADMIN)
    workspace = SimpleNamespace(id=11, name="Grid")
    owner_member = SimpleNamespace(workspace_id=11, user_id=1, role=WorkspaceRole.OWNER)

    monkeypatch.setattr(deps, "verify_token", lambda tok: "1" if tok == "ok" else None)

    test_app = FastAPI()

    async def fake_db() -> Any:
        yield _make_db_mock(admin_user, workspace, owner_member)

    test_app.dependency_overrides[database.get_db] = fake_db

    @test_app.get("/optional")
    async def opt_route(
        user: Any = Depends(deps.get_optional_current_user),
    ) -> dict[str, int | None]:
        return {"user_id": None if user is None else user.id}

    @test_app.get("/admin")
    async def admin_route(user: Any = Depends(deps.require_admin)) -> dict[str, int]:
        return {"admin_id": user.id}

    @test_app.get("/ws-admin")
    async def ws_admin_route(
        ws_pair: Any = Depends(deps.require_workspace_admin),
    ) -> dict[str, int]:
        ws, _mem = ws_pair
        return {"workspace_id": ws.id}

    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        assert (await client.get("/optional")).json() == {"user_id": None}
        assert (
            await client.get("/optional", headers={"Authorization": "Bearer ok"})
        ).json() == {"user_id": 1}
        assert (
            await client.get("/optional", headers={"Authorization": "Bearer bad"})
        ).status_code == 401
        assert (
            await client.get("/admin", headers={"Authorization": "Bearer ok"})
        ).json() == {"admin_id": 1}
        assert (
            await client.get(
                "/ws-admin",
                headers={"Authorization": "Bearer ok", "X-Workspace-ID": "11"},
            )
        ).json() == {"workspace_id": 11}
        assert (
            await client.get(
                "/ws-admin",
                headers={"Authorization": "Bearer ok", "X-Workspace-ID": "0"},
            )
        ).status_code == 400
