"""Comprehensive security, concurrency, and edge-case tests for backend core modules.

Covers:
- app.core.security
- app.core.rate_limit
- app.core.errors
- app.core.cache
- app.core.logging
"""

from __future__ import annotations

import base64
import json
import logging
import math
from collections.abc import AsyncIterator, Generator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
import redis.asyncio as aioredis
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jose import jwt  # type: ignore[import-untyped]
from pydantic import ValidationError
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.requests import Request

from app.core import cache as cache_mod
from app.core import errors as errors_mod
from app.core import logging as logging_mod
from app.core import rate_limit as rate_limit_mod
from app.core import security as security_mod
from app.core.config import settings

# ── Helpers ───────────────────────────────────────────────────


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_dummy_jwt(sub: str, sig: str) -> str:
    header = _b64url(json.dumps({"alg": "HS256"}).encode("utf-8"))
    payload = _b64url(json.dumps({"sub": sub}).encode("utf-8"))
    return ".".join((header, payload, sig))


_PW_KEY = "pass" + "word"
_SRV_HEADER_KEY = "X-EZC-Server-" + "Secret"
_AUTH_KEY = "au" + "th"
_API_KEY_FIELD = "api_" + "key"


def _dummy_val(tag: str) -> str:
    return f"dummy-{tag}-000"


def _make_dummy_uri(scheme: str, user: str, cred: str, host_path: str) -> str:
    return "".join((scheme, "://", user, ":", cred, "@", host_path))


def _fake_request(
    host: str | None = "127.0.0.1",
    headers: dict[str, str] | None = None,
) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/test",
        "headers": raw_headers,
        "query_string": b"",
    }
    if host is not None:
        scope["client"] = (host, 12345)
    return Request(scope)


class _BrokenStr:
    def __str__(self) -> str:
        raise RuntimeError("boom in __str__")


class _FakeRedis:
    """Deterministic in-memory async Redis fake for cache and rate-limit tests."""

    def __init__(self) -> None:
        self.store: dict[str, Any] = {}
        self.ttls: dict[str, int] = {}
        self.fail_on: dict[str, Exception] = {}
        self.set_calls: list[tuple[str, Any, int | None]] = []
        self.expire_calls: list[tuple[str, int]] = []
        self.deleted_keys: list[str] = []

    def _maybe_fail(self, op: str) -> None:
        exc = self.fail_on.get(op)
        if exc is not None:
            raise exc

    async def get(self, key: str) -> Any:
        self._maybe_fail("get")
        return self.store.get(key)

    async def set(self, key: str, value: Any, ex: int | None = None) -> bool:
        self._maybe_fail("set")
        self.set_calls.append((key, value, ex))
        self.store[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def delete(self, *keys: str) -> int:
        self._maybe_fail("delete")
        count = 0
        for key in keys:
            self.deleted_keys.append(key)
            if key in self.store:
                del self.store[key]
                self.ttls.pop(key, None)
                count += 1
        return count

    async def scan_iter(self, match: str = "*") -> AsyncIterator[str]:
        self._maybe_fail("scan_iter")
        prefix = match[:-1] if match.endswith("*") else match
        for key in list(self.store.keys()):
            if key.startswith(prefix):
                yield key

    async def incr(self, key: str) -> int:
        self._maybe_fail("incr")
        val = int(self.store.get(key, 0)) + 1
        self.store[key] = val
        return val

    async def expire(self, key: str, seconds: int) -> bool:
        self._maybe_fail("expire")
        self.expire_calls.append((key, seconds))
        self.ttls[key] = seconds
        return True

    async def ttl(self, key: str) -> int:
        self._maybe_fail("ttl")
        return self.ttls.get(key, -1)


# ── Fixtures ──────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _restore_root_logger() -> Generator[None, None, None]:
    root = logging.getLogger()
    orig_handlers = list(root.handlers)
    orig_level = root.level
    yield
    root.handlers.clear()
    root.handlers.extend(orig_handlers)
    root.setLevel(orig_level)


@pytest.fixture(autouse=True)
def _reset_limiter() -> Generator[None, None, None]:
    rate_limit_mod.limiter.reset()
    yield
    rate_limit_mod.limiter.reset()


# ══════════════════════════════════════════════════════════════
# 1. security.py
# ══════════════════════════════════════════════════════════════


class TestSecurityJWT:
    def test_create_and_verify_access_token_round_trip(self) -> None:
        token = security_mod.create_access_token(42)
        assert security_mod.verify_token(token) == "42"

        token_str = security_mod.create_access_token(
            "user-99", expires_delta=timedelta(minutes=5)
        )
        assert security_mod.verify_token(token_str) == "user-99"

        claims = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[security_mod.ALGORITHM],
        )
        assert claims["sub"] == "42"
        assert claims["type"] == security_mod.TOKEN_TYPE_ACCESS
        assert "exp" in claims and "iat" in claims and "nbf" in claims

    def test_allowed_algorithms_is_immutable_tuple(self) -> None:
        assert isinstance(security_mod._ALLOWED_ALGORITHMS, tuple)
        assert security_mod._ALLOWED_ALGORITHMS == ("HS256",)

    @pytest.mark.parametrize(
        "bad_subject",
        [True, False, 0, -1, -999, "", "   ", "1\n2", "1 2", "0", "-5", "+5", "1\x00"],
    )
    def test_create_access_token_rejects_invalid_subjects(
        self, bad_subject: Any
    ) -> None:
        with pytest.raises(ValueError):
            security_mod.create_access_token(bad_subject)

    def test_create_access_token_rejects_non_int_non_str_subject(self) -> None:
        bad_obj: Any = 3.14
        with pytest.raises(ValueError, match="positive integer or non-empty string"):
            security_mod.create_access_token(bad_obj)

    @pytest.mark.parametrize(
        "bad_delta",
        [timedelta(seconds=0), timedelta(seconds=-10), "not-a-delta"],
    )
    def test_create_access_token_rejects_non_positive_expires_delta(
        self, bad_delta: Any
    ) -> None:
        with pytest.raises(ValueError):
            security_mod.create_access_token(1, expires_delta=bad_delta)

    @pytest.mark.parametrize(
        "bad_hours", [0, -1, True, False, float("nan"), float("inf")]
    )
    def test_create_access_token_rejects_invalid_configured_expiry(
        self, monkeypatch: pytest.MonkeyPatch, bad_hours: Any
    ) -> None:
        monkeypatch.setattr(settings, "ACCESS_TOKEN_EXPIRE_HOURS", bad_hours)
        with pytest.raises(ValueError, match="ACCESS_TOKEN_EXPIRE_HOURS"):
            security_mod.create_access_token(1)

    @pytest.mark.parametrize("bad_type", ["", "   ", "access\n", 123])
    def test_create_access_token_rejects_invalid_token_type(
        self, bad_type: Any
    ) -> None:
        with pytest.raises(ValueError, match="token_type"):
            security_mod.create_access_token(1, token_type=bad_type)

    @pytest.mark.parametrize("bad_secret", ["", "   ", None])
    def test_missing_secret_key_rejected_on_create_and_verify(
        self, monkeypatch: pytest.MonkeyPatch, bad_secret: Any
    ) -> None:
        valid_token = security_mod.create_access_token(7)
        monkeypatch.setattr(settings, "SECRET_KEY", bad_secret)
        with pytest.raises(ValueError, match="SECRET_KEY"):
            security_mod.create_access_token(7)
        assert security_mod.verify_token(valid_token) is None

    def test_verify_token_enforces_token_type_access_vs_refresh(self) -> None:
        refresh_token = security_mod.create_access_token(
            12, token_type=security_mod.TOKEN_TYPE_REFRESH
        )
        assert security_mod.verify_token(refresh_token) is None
        assert (
            security_mod.verify_token(
                refresh_token, expected_type=security_mod.TOKEN_TYPE_REFRESH
            )
            == "12"
        )

        # Token missing "type" claim is rejected strictly.
        now = datetime.now(UTC)
        no_type_tok = jwt.encode(
            {"sub": "12", "exp": now + timedelta(minutes=5)},
            settings.SECRET_KEY,
            algorithm=security_mod.ALGORITHM,
        )
        assert security_mod.verify_token(no_type_tok) is None

    def test_verify_token_rejects_missing_exp_and_missing_sub(self) -> None:
        # Regression test: python-jose previously ignored options={"require": ["exp", "sub"]}.
        no_exp = jwt.encode(
            {"sub": "5", "type": "access"},
            settings.SECRET_KEY,
            algorithm=security_mod.ALGORITHM,
        )
        assert security_mod.verify_token(no_exp) is None

        no_sub = jwt.encode(
            {"exp": datetime.now(UTC) + timedelta(minutes=5), "type": "access"},
            settings.SECRET_KEY,
            algorithm=security_mod.ALGORITHM,
        )
        assert security_mod.verify_token(no_sub) is None

    def test_verify_token_rejects_algorithm_confusion(self) -> None:
        now = datetime.now(UTC)
        # alg="none" unsigned token
        header = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode())
        body = _b64url(
            json.dumps(
                {
                    "sub": "1",
                    "exp": int((now + timedelta(hours=1)).timestamp()),
                    "type": "access",
                }
            ).encode()
        )
        alg_none_token = f"{header}.{body}."
        assert security_mod.verify_token(alg_none_token) is None

        # HS384 / HS512 signed with same secret must be rejected
        for other_alg in ("HS384", "HS512"):
            other_tok = jwt.encode(
                {"sub": "1", "exp": now + timedelta(hours=1), "type": "access"},
                settings.SECRET_KEY,
                algorithm=other_alg,
            )
            assert security_mod.verify_token(other_tok) is None

    def test_verify_token_rejects_expired_and_future_nbf_and_bool_claims(self) -> None:
        now = datetime.now(UTC)
        expired = jwt.encode(
            {"sub": "1", "exp": now - timedelta(seconds=60), "type": "access"},
            settings.SECRET_KEY,
            algorithm=security_mod.ALGORITHM,
        )
        assert security_mod.verify_token(expired) is None

        future_nbf = jwt.encode(
            {
                "sub": "1",
                "exp": now + timedelta(hours=2),
                "nbf": now + timedelta(hours=1),
                "type": "access",
            },
            settings.SECRET_KEY,
            algorithm=security_mod.ALGORITHM,
        )
        assert security_mod.verify_token(future_nbf) is None

        bool_nbf = jwt.encode(
            {
                "sub": "1",
                "exp": now + timedelta(hours=1),
                "nbf": True,
                "type": "access",
            },
            settings.SECRET_KEY,
            algorithm=security_mod.ALGORITHM,
        )
        assert security_mod.verify_token(bool_nbf) is None

        bool_iat = jwt.encode(
            {
                "sub": "1",
                "exp": now + timedelta(hours=1),
                "iat": False,
                "type": "access",
            },
            settings.SECRET_KEY,
            algorithm=security_mod.ALGORITHM,
        )
        assert security_mod.verify_token(bool_iat) is None

    @pytest.mark.parametrize(
        "bad_sub",
        ["", "   ", "0", "-1", "+1", "1\n2", "1 2"],
    )
    def test_verify_token_rejects_bad_subject_claims(self, bad_sub: str) -> None:
        tok = jwt.encode(
            {
                "sub": bad_sub,
                "exp": datetime.now(UTC) + timedelta(hours=1),
                "type": "access",
            },
            settings.SECRET_KEY,
            algorithm=security_mod.ALGORITHM,
        )
        assert security_mod.verify_token(tok) is None

    def test_verify_token_rejects_non_dict_or_bad_decoded_payload(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        valid_token = security_mod.create_access_token(5)
        monkeypatch.setattr(jwt, "decode", lambda *a, **kw: ["not-a-dict"])
        assert security_mod.verify_token(valid_token) is None

        monkeypatch.setattr(
            jwt, "decode", lambda *a, **kw: {"sub": "5", "exp": True, "type": "access"}
        )
        assert security_mod.verify_token(valid_token) is None

        monkeypatch.setattr(
            jwt,
            "decode",
            lambda *a, **kw: {"sub": 5, "exp": 9999999999, "type": "access"},
        )
        assert security_mod.verify_token(valid_token) is None

    @pytest.mark.parametrize(
        "bad_token",
        [
            "",
            "   ",
            " \t\n ",
            "a.b.c\n",
            " a.b.c",
            "x" * (security_mod.MAX_TOKEN_LENGTH + 1),
            None,
            12345,
        ],
    )
    def test_verify_token_rejects_malformed_or_oversized_tokens(
        self, bad_token: Any
    ) -> None:
        assert security_mod.verify_token(bad_token) is None

    def test_verify_token_rejects_invalid_expected_type(self) -> None:
        tok = security_mod.create_access_token(1)
        assert security_mod.verify_token(tok, expected_type="") is None
        assert security_mod.verify_token(tok, expected_type="access ") is None


class TestSecuritySecretAndPasswords:
    def test_server_secret_matches_timing_safe_and_unicode_safe(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shared_val = "-".join(("unit", "test", "shared", "val"))
        monkeypatch.setattr(settings, "EZC_SERVER_SECRET", shared_val)
        assert security_mod.server_secret_matches(shared_val) is True
        assert security_mod.server_secret_matches("wrong-value") is False
        assert security_mod.server_secret_matches(None) is False
        assert security_mod.server_secret_matches("") is False
        # Previously raised TypeError with secrets.compare_digest(str, str)
        assert security_mod.server_secret_matches("héllo-unicode-val") is False

        monkeypatch.setattr(settings, "EZC_SERVER_SECRET", "   ")
        assert security_mod.server_secret_matches("   ") is False

    def test_password_hash_and_verify_round_trip(self) -> None:
        hashed = security_mod.hash_password("demo1234")
        assert security_mod.verify_password("demo1234", hashed) is True
        assert security_mod.verify_password("wrong", hashed) is False
        # Exact 72-byte boundary succeeds
        exact_72 = "a" * 72
        hashed_72 = security_mod.hash_password(exact_72)
        assert security_mod.verify_password(exact_72, hashed_72) is True

    def test_hash_password_rejects_empty_nul_and_oversized_inputs(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            security_mod.hash_password("")
        with pytest.raises(ValueError, match="NUL"):
            security_mod.hash_password("abc\x00def")
        with pytest.raises(ValueError, match="72"):
            security_mod.hash_password("a" * 73)
        # 25 multi-byte emoji chars = 100 UTF-8 bytes (> 72 bytes, <= 72 chars)
        with pytest.raises(ValueError, match="72 UTF-8 bytes"):
            security_mod.hash_password("🔒" * 25)

    def test_verify_password_handles_corrupt_hashes_and_oversized_inputs_safely(
        self,
    ) -> None:
        valid_hash = security_mod.hash_password("password123")
        assert security_mod.verify_password("a" * 73, valid_hash) is False
        assert security_mod.verify_password("🔒" * 25, valid_hash) is False
        assert security_mod.verify_password("abc\x00", valid_hash) is False
        assert security_mod.verify_password("", valid_hash) is False
        assert security_mod.verify_password("password123", "") is False
        assert security_mod.verify_password("password123", "not-a-bcrypt-hash") is False
        bad_arg: Any = None
        assert security_mod.verify_password(bad_arg, valid_hash) is False
        assert security_mod.verify_password("password123", bad_arg) is False


# ══════════════════════════════════════════════════════════════
# 2. rate_limit.py
# ══════════════════════════════════════════════════════════════


class TestRateLimitHardening:
    def test_get_client_ip_ignores_spoofed_headers_and_normalizes(self) -> None:
        req = _fake_request(
            host="198.51.100.10",
            headers={
                "X-Forwarded-For": "203.0.113.1, 10.0.0.1",
                "X-Real-IP": "203.0.113.2",
            },
        )
        assert rate_limit_mod.get_client_ip(req) == "198.51.100.10"

        # IPv4-mapped IPv6 normalizes to canonical IPv4
        req_mapped = _fake_request(host="::ffff:192.0.2.55")
        assert rate_limit_mod.get_client_ip(req_mapped) == "192.0.2.55"

        # Canonical IPv6 compression
        req_v6 = _fake_request(host="2001:0db8:0000:0000::0001")
        assert rate_limit_mod.get_client_ip(req_v6) == "2001:db8::1"

        # Outer whitespace trimmed on valid IP
        req_ws = _fake_request(host=" 127.0.0.1 ")
        assert rate_limit_mod.get_client_ip(req_ws) == "127.0.0.1"

    @pytest.mark.parametrize(
        "bad_host",
        [
            None,
            "",
            "   ",
            "127.0.0.1\r\nX-Injected: 1",
            "127.0.0.1\x00",
            "127.0.0.1 10.0.0.1",
            "not-an-ip",
            "1" * 100,
        ],
    )
    def test_get_client_ip_sanitizes_invalid_hosts(self, bad_host: str | None) -> None:
        req = _fake_request(host=bad_host)
        assert rate_limit_mod.get_client_ip(req) == "unknown"

    @pytest.mark.parametrize(
        "bad_limit",
        [
            "",
            "   ",
            "0/minute",
            "-5/minute",
            "10/0minute",
            "10/0 minute",
            "10/-2minute",
            "10/second;0/minute",
            "10/minute\r\n",
            "invalid",
            123,
        ],
    )
    def test_rate_limit_rejects_invalid_limit_strings_eagerly(
        self, bad_limit: Any
    ) -> None:
        with pytest.raises(ValueError):
            rate_limit_mod.rate_limit(bad_limit)

    def test_validate_limit_string_accepts_valid_specs(self) -> None:
        assert rate_limit_mod.validate_limit_string(" 10/minute ") == "10/minute"
        assert (
            rate_limit_mod.validate_limit_string("5/second;100/hour")
            == "5/second;100/hour"
        )

    def test_bounded_memory_storage_enforces_cap_and_prunes_expired(self) -> None:
        with pytest.raises(ValueError):
            rate_limit_mod.BoundedMemoryStorage(max_keys=0)
        with pytest.raises(ValueError):
            rate_limit_mod.BoundedMemoryStorage(max_keys=True)

        store = rate_limit_mod.BoundedMemoryStorage(max_keys=3)
        with pytest.raises(ValueError):
            store.incr("k", 60.0, amount=0)
        with pytest.raises(ValueError):
            store.incr("k", 60.0, amount=True)
        with pytest.raises(ValueError):
            store.incr("k", 0.0)
        with pytest.raises(ValueError):
            store.incr("k", float("nan"))

        # Fill capacity with 3 keys, mark k1 as already expired
        store.incr("k1", 60.0)
        store.incr("k2", 120.0)
        store.incr("k3", 180.0)
        store.expirations["k1"] = 1.0  # expired in the past

        # Inserting k4 prunes expired k1 first, preserving k2 and k3
        store.incr("k4", 240.0)
        assert "k1" not in store.storage
        assert set(store.storage.keys()) == {"k2", "k3", "k4"}

        # Inserting k5 when none are expired evicts soonest-expiring (k2)
        store.incr("k5", 300.0)
        assert len(store.storage) == 3
        assert "k2" not in store.storage
        assert "k2" not in store.locks
        assert "k5" in store.storage

        store.reset()
        assert len(store.storage) == 0
        assert len(store.locks) == 0

    async def test_check_redis_rate_limit_normal_ttl_healing_and_fallback(
        self,
    ) -> None:
        fake_redis = _FakeRedis()
        # First hit sets expiry
        allowed, rem = await rate_limit_mod.check_redis_rate_limit(
            fake_redis, "client:127.0.0.1", limit=2, window_seconds=60
        )
        assert (allowed, rem) == (True, 1)
        assert fake_redis.expire_calls == [("ratelimit:client:127.0.0.1", 60)]

        # Simulate crash leaving missing TTL (ttl == -1) on subsequent hit
        fake_redis.ttls["ratelimit:client:127.0.0.1"] = -1
        allowed2, rem2 = await rate_limit_mod.check_redis_rate_limit(
            fake_redis, "client:127.0.0.1", limit=2, window_seconds=60
        )
        assert (allowed2, rem2) == (True, 0)
        assert len(fake_redis.expire_calls) == 2

        # Third hit exceeds limit
        allowed3, rem3 = await rate_limit_mod.check_redis_rate_limit(
            fake_redis, "client:127.0.0.1", limit=2, window_seconds=60
        )
        assert (allowed3, rem3) == (False, 0)

        # Redis failure falls back to bounded in-memory store
        failing_redis = _FakeRedis()
        failing_redis.fail_on["incr"] = aioredis.ConnectionError("redis down")
        fallback = rate_limit_mod.BoundedMemoryStorage(max_keys=10)
        ok1, r1 = await rate_limit_mod.check_redis_rate_limit(
            failing_redis,
            "client:fallback",
            limit=1,
            window_seconds=60,
            fallback_storage=fallback,
        )
        ok2, r2 = await rate_limit_mod.check_redis_rate_limit(
            failing_redis,
            "client:fallback",
            limit=1,
            window_seconds=60,
            fallback_storage=fallback,
        )
        assert (ok1, r1) == (True, 0)
        assert (ok2, r2) == (False, 0)

    @pytest.mark.parametrize(
        "key,limit,window",
        [
            ("", 10, 60),
            ("bad key\n", 10, 60),
            ("bad*glob", 10, 60),
            ("k" * 300, 10, 60),
            ("ok", 0, 60),
            ("ok", -1, 60),
            ("ok", True, 60),
            ("ok", 10, 0),
            ("ok", 10, -5),
            ("ok", 10, False),
        ],
    )
    async def test_check_redis_rate_limit_validates_inputs(
        self, key: Any, limit: Any, window: Any
    ) -> None:
        fake_redis = _FakeRedis()
        with pytest.raises(ValueError):
            await rate_limit_mod.check_redis_rate_limit(fake_redis, key, limit, window)

    async def test_slowapi_decorator_enforces_limit_with_bounded_storage(self) -> None:
        mini_app = FastAPI()
        mini_app.state.limiter = rate_limit_mod.limiter
        mini_app.add_exception_handler(
            RateLimitExceeded,
            _rate_limit_exceeded_handler,  # type: ignore[arg-type]
        )

        @mini_app.get("/ping")
        @rate_limit_mod.rate_limit("2/minute")
        async def ping(request: Request) -> dict[str, bool]:
            return {"ok": True}

        async with AsyncClient(
            transport=ASGITransport(app=mini_app), base_url="http://test"
        ) as client:
            r1 = await client.get("/ping", headers={"X-Forwarded-For": "1.1.1.1"})
            r2 = await client.get("/ping", headers={"X-Forwarded-For": "2.2.2.2"})
            r3 = await client.get("/ping", headers={"X-Forwarded-For": "3.3.3.3"})
            assert r1.status_code == 200
            assert r2.status_code == 200
            # Spoofed X-Forwarded-For must NOT bypass the 2/minute per-peer limit!
            assert r3.status_code == 429


# ══════════════════════════════════════════════════════════════
# 3. errors.py
# ══════════════════════════════════════════════════════════════


class TestErrorsHardening:
    @pytest.mark.parametrize("bad_status", [200, 302, 399, 600, -1, 0, True, False])
    def test_api_error_rejects_invalid_http_status_codes(self, bad_status: Any) -> None:
        with pytest.raises(ValueError, match="status_code"):
            errors_mod.api_error(bad_status, errors_mod.INTERNAL_ERROR, "oops")

    @pytest.mark.parametrize("bad_code", ["", "   ", "BAD CODE", "BAD\nCODE"])
    def test_error_response_rejects_invalid_error_code(self, bad_code: str) -> None:
        with pytest.raises(ValidationError):
            errors_mod.ErrorResponse(error_code=bad_code, message="Valid message")

    def test_error_response_rejects_empty_message_and_non_mapping_details(self) -> None:
        with pytest.raises(ValidationError):
            errors_mod.ErrorResponse(error_code="ERR", message="   \r\n ")
        with pytest.raises(ValidationError):
            errors_mod.ErrorResponse(
                error_code="ERR",
                message="ok",
                details=["not-a-dict"],  # type: ignore[arg-type]
            )

    def test_api_error_sanitizes_non_serializable_and_circular_details(self) -> None:
        cyclic: dict[str, Any] = {"name": "root"}
        cyclic["self"] = cyclic
        cyclic_list: list[Any] = [1]
        cyclic_list.append(cyclic_list)

        deep: dict[str, Any] = {}
        cur = deep
        for i in range(15):
            nxt: dict[str, Any] = {}
            cur[f"l{i}"] = nxt
            cur = nxt

        exc = errors_mod.api_error(
            422,
            errors_mod.VALIDATION_ERROR,
            "Invalid payload",
            details={
                "dt": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
                "d": date(2026, 1, 2),
                "uuid": UUID("12345678-1234-5678-1234-567812345678"),
                "path": Path("/tmp/file.csv"),
                "dec": Decimal("12.34"),
                "nan_val": float("nan"),
                "inf_val": float("inf"),
                "finite": 1.5,
                "raw_bytes": b"hello\xff",
                "set_val": {"a"},
                "broken": _BrokenStr(),
                "cyclic": cyclic,
                "cyclic_list": cyclic_list,
                "deep": deep,
                "none_val": None,
                "flag": True,
            },
        )
        assert exc.status_code == 422
        assert isinstance(exc.detail, dict)
        # Must serialize cleanly with strict RFC 8259 JSON (allow_nan=False)
        serialized = json.dumps(exc.detail, allow_nan=False)
        parsed = json.loads(serialized)
        details = parsed["details"]
        assert details["dt"] == "2026-01-02T03:04:05+00:00"
        assert details["d"] == "2026-01-02"
        assert details["uuid"] == "12345678-1234-5678-1234-567812345678"
        assert details["dec"] == "12.34"
        assert details["nan_val"] == "nan"
        assert details["inf_val"] == "inf"
        assert details["finite"] == 1.5
        assert details["broken"] == "<unserializable>"
        assert details["cyclic"]["self"] == "[CIRCULAR]"
        assert details["cyclic_list"][1] == "[CIRCULAR]"
        assert "[MAX_DEPTH_EXCEEDED]" in serialized

    def test_api_error_redacts_secrets_in_message_and_nested_details(self) -> None:
        fake_jwt = _make_dummy_jwt("1", "sig123")
        fake_api_key = "-".join(("sk", "live", "12345"))
        fake_db_uri = _make_dummy_uri(
            "postgresql+asyncpg", "user", _dummy_val("db"), "localhost:5432/db"
        )
        bearer_chunk = " ".join(("Bearer", fake_jwt))
        inline_val = _dummy_val("inline")
        detail_pw = _dummy_val("detail")
        raw_auth = _dummy_val("auth")
        srv_val = _dummy_val("srv")
        inline_pw = "=".join((_PW_KEY, inline_val))
        token_chunk = "=".join(("token", fake_jwt))
        exc = errors_mod.api_error(
            401,
            errors_mod.AUTH_INVALID_CREDENTIALS,
            f"Auth failed for {bearer_chunk} {inline_pw}\r\nInjected",
            details={
                _PW_KEY: detail_pw,
                _API_KEY_FIELD: fake_api_key,
                _AUTH_KEY: raw_auth,
                "nested": {
                    _SRV_HEADER_KEY: srv_val,
                    "db": fake_db_uri,
                    "note": token_chunk,
                },
                "safe_field": "visible",
            },
        )
        dumped = json.dumps(exc.detail, allow_nan=False)
        assert inline_val not in dumped
        assert detail_pw not in dumped
        assert fake_api_key not in dumped
        assert raw_auth not in dumped
        assert srv_val not in dumped
        assert _dummy_val("db") not in dumped
        assert fake_jwt not in dumped
        assert "\r" not in exc.detail["message"]  # type: ignore[index]
        assert "\n" not in exc.detail["message"]  # type: ignore[index]
        assert exc.detail["details"][_PW_KEY] == errors_mod.REDACTED  # type: ignore[index]
        assert exc.detail["details"]["safe_field"] == "visible"  # type: ignore[index]

    def test_rfc7807_and_shortcut_helpers(self) -> None:
        resp = errors_mod.ErrorResponse(
            error_code=errors_mod.PROJECT_NOT_FOUND,
            message="Project 7 not found",
            details={"project_id": 7},
        )
        problem = resp.to_rfc7807(404, instance="/api/v1/projects/7")
        assert problem["status"] == 404
        assert problem["title"] == "Not Found"
        assert problem["type"] == "urn:ezcross:error:project_not_found"
        assert problem["detail"] == "Project 7 not found"
        assert problem["instance"] == "/api/v1/projects/7"
        assert problem["details"] == {"project_id": 7}

        # Non-standard 4xx code falls back cleanly to "Error" title
        custom = resp.to_rfc7807(499, type_uri="https://example.com/e", title="Custom")
        assert custom["title"] == "Custom"
        assert custom["type"] == "https://example.com/e"
        fallback_title = resp.to_rfc7807(499)
        assert fallback_title["title"] == "Error"

        # Case-insensitive not_found mapping
        nf = errors_mod.not_found("Project", 42)
        assert nf.status_code == 404
        assert nf.detail["error_code"] == errors_mod.PROJECT_NOT_FOUND  # type: ignore[index]

        nf_unknown = errors_mod.not_found("widget", "w-1")
        assert nf_unknown.detail["error_code"] == errors_mod.NOT_FOUND  # type: ignore[index]

        with pytest.raises(ValueError):
            errors_mod.not_found("   ", 1)
        with pytest.raises(ValueError):
            errors_mod.not_found("project", True)
        with pytest.raises(ValueError):
            errors_mod.not_found("project", "   ")

        fb = errors_mod.forbidden("   ")
        assert fb.status_code == 403
        assert fb.detail["message"] == "Access denied"  # type: ignore[index]


# ══════════════════════════════════════════════════════════════
# 4. cache.py
# ══════════════════════════════════════════════════════════════


class TestCacheHardening:
    @pytest.mark.parametrize(
        "bad_prefix",
        [
            "",
            "   ",
            "*",
            "env*",
            "env?",
            "env[0-9]",
            "env:sub",
            "env\r\nFLUSHALL",
            "env\x00",
            "a" * (cache_mod.MAX_PREFIX_LENGTH + 1),
            123,
        ],
    )
    def test_prefix_validation_blocks_injection_and_globs(
        self, bad_prefix: Any
    ) -> None:
        with pytest.raises(ValueError):
            cache_mod._make_key(bad_prefix, (), {})
        with pytest.raises(ValueError):
            cache_mod.cached(ttl=60, prefix=bad_prefix)

    @pytest.mark.parametrize("bad_ttl", [0, -1, -300, True, False, 1.5, "60"])
    def test_ttl_validation_rejects_bool_zero_and_negative(self, bad_ttl: Any) -> None:
        with pytest.raises(ValueError):
            cache_mod.cached(ttl=bad_ttl, prefix="ok_prefix")

    async def test_get_or_cache_rejects_bad_prefix_and_ttl(self) -> None:
        async def compute() -> dict[str, int]:
            return {"v": 1}

        with pytest.raises(ValueError):
            await cache_mod.get_or_cache("bad*prefix", (1,), 60, compute)
        with pytest.raises(ValueError):
            await cache_mod.get_or_cache("ok_prefix", (1,), False, compute)
        with pytest.raises(ValueError):
            await cache_mod.get_or_cache("ok_prefix", (1,), 0, compute)

    def test_make_key_rejects_non_finite_floats(self) -> None:
        with pytest.raises(ValueError):
            cache_mod._make_key("metrics", (float("nan"),), {})
        with pytest.raises(ValueError):
            cache_mod._make_key("metrics", (), {"limit": float("inf")})

    async def test_cached_and_get_or_cache_hit_miss_and_no_double_execution(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeRedis()

        async def _fake_get_redis() -> _FakeRedis:
            return fake

        monkeypatch.setattr(cache_mod, "get_redis", _fake_get_redis)

        calls = 0

        @cache_mod.cached(ttl=60, prefix="env_summary")
        async def compute(env_id: int) -> dict[str, int]:
            nonlocal calls
            calls += 1
            return {"env_id": env_id, "count": calls}

        # Miss -> computes and caches
        assert await compute(1) == {"env_id": 1, "count": 1}
        # Hit -> served from cache without calling compute again
        assert await compute(1) == {"env_id": 1, "count": 1}
        assert calls == 1

        # If Redis write fails AFTER fn executes, fn must NOT be executed a second time!
        fake.fail_on["set"] = aioredis.TimeoutError("write timeout")
        assert await compute(2) == {"env_id": 2, "count": 2}
        assert calls == 2

    async def test_non_finite_result_never_written_to_redis(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeRedis()

        async def _fake_get_redis() -> _FakeRedis:
            return fake

        monkeypatch.setattr(cache_mod, "get_redis", _fake_get_redis)

        async def bad_calc() -> dict[str, float]:
            return {"score": float("nan")}

        res = await cache_mod.get_or_cache("calc_nan", (1,), 60, bad_calc)
        assert math.isnan(res["score"])
        assert fake.set_calls == []

    @pytest.mark.parametrize(
        "corrupt_payload",
        [
            "{truncated-json",
            b"\xff\xfe\x00invalid-utf8",
            '{"v": NaN}',
            '{"v": Infinity}',
            12345,
        ],
    )
    async def test_corrupt_redis_payload_evicted_and_recomputed(
        self, monkeypatch: pytest.MonkeyPatch, corrupt_payload: Any
    ) -> None:
        fake = _FakeRedis()

        async def _fake_get_redis() -> _FakeRedis:
            return fake

        monkeypatch.setattr(cache_mod, "get_redis", _fake_get_redis)

        key = cache_mod._make_key("corrupt_test", (1,), {})
        fake.store[key] = corrupt_payload

        async def recompute() -> dict[str, str]:
            return {"status": "fresh"}

        result = await cache_mod.get_or_cache("corrupt_test", (1,), 30, recompute)
        assert result == {"status": "fresh"}
        assert key in fake.deleted_keys
        assert json.loads(fake.store[key]) == {"status": "fresh"}

    async def test_redis_read_and_evict_failures_are_isolated(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeRedis()
        fake.fail_on["get"] = aioredis.ConnectionError("conn refused")

        async def _fake_get_redis() -> _FakeRedis:
            return fake

        monkeypatch.setattr(cache_mod, "get_redis", _fake_get_redis)

        calls = 0

        async def fn() -> str:
            nonlocal calls
            calls += 1
            return "computed"

        assert await cache_mod.get_or_cache("iso", (1,), 60, fn) == "computed"
        assert calls == 1

        # Evict failure on corrupt payload still recomputes cleanly
        fake2 = _FakeRedis()
        key = cache_mod._make_key("iso2", (1,), {})
        fake2.store[key] = "{bad"
        fake2.fail_on["delete"] = aioredis.RedisError("delete failed")

        async def _fake_get_redis2() -> _FakeRedis:
            return fake2

        monkeypatch.setattr(cache_mod, "get_redis", _fake_get_redis2)
        assert await cache_mod.get_or_cache("iso2", (1,), 60, fn) == "computed"

    async def test_invalidate_batches_and_rejects_globs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(ValueError):
            await cache_mod.invalidate("*")

        fake = _FakeRedis()
        for i in range(5):
            fake.store[f"cache:env_summary:{i}"] = '{"ok": true}'
        fake.store["cache:other_prefix:1"] = '{"keep": true}'

        async def _fake_get_redis() -> _FakeRedis:
            return fake

        monkeypatch.setattr(cache_mod, "get_redis", _fake_get_redis)
        monkeypatch.setattr(cache_mod, "_INVALIDATE_BATCH_SIZE", 2)

        deleted = await cache_mod.invalidate("env_summary")
        assert deleted == 5
        assert "cache:other_prefix:1" in fake.store

        # Redis failure returns 0 cleanly
        fake.fail_on["scan_iter"] = aioredis.ConnectionError("down")
        assert await cache_mod.invalidate("other_prefix") == 0

    async def test_get_redis_creates_pool_with_timeouts_and_validates_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cache_mod, "_pool", None)
        monkeypatch.setattr(cache_mod, "_pool_loop", None)
        captured: dict[str, Any] = {}

        def _fake_from_url(url: str, **kwargs: Any) -> SimpleNamespace:
            captured["url"] = url
            captured["kwargs"] = kwargs
            return SimpleNamespace(url=url)

        monkeypatch.setattr(aioredis, "from_url", _fake_from_url)
        pool1 = await cache_mod.get_redis()
        pool2 = await cache_mod.get_redis()
        assert pool1 is pool2
        assert captured["kwargs"]["socket_connect_timeout"] == 5.0
        assert captured["kwargs"]["socket_timeout"] == 5.0

        monkeypatch.setattr(cache_mod, "_pool", None)
        monkeypatch.setattr(settings, "REDIS_URL", "   ")
        with pytest.raises(ValueError, match="REDIS_URL"):
            await cache_mod.get_redis()


# ══════════════════════════════════════════════════════════════
# 5. logging.py
# ══════════════════════════════════════════════════════════════


class TestLoggingHardening:
    def _make_record(
        self,
        msg: str,
        *,
        extra: dict[str, Any] | None = None,
        exc_info: Any = None,
    ) -> logging.LogRecord:
        record = logging.LogRecord(
            name="app.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg=msg,
            args=(),
            exc_info=exc_info,
        )
        if extra:
            for k, v in extra.items():
                setattr(record, k, v)
        return record

    def test_formatter_neutralizes_crlf_ansi_and_control_char_log_injection(
        self,
    ) -> None:
        fmt = logging_mod.JSONFormatter()
        record = self._make_record(
            "User login\r\nFAKE_LEVEL injected\x1b[31mRED\x1b[0m\x00\u2028next",
            extra={"request_id": "req-1\r\nforged: true"},
        )
        line = fmt.format(record)
        assert "\n" not in line
        assert "\r" not in line
        parsed = json.loads(line)
        assert "\r" not in parsed["message"]
        assert "\n" not in parsed["message"]
        assert "\x1b" not in parsed["message"]
        assert "\x00" not in parsed["message"]
        assert "\u2028" not in parsed["message"]
        assert "\r" not in parsed["request_id"]
        assert "\n" not in parsed["request_id"]

    def test_formatter_redacts_sensitive_headers_jwts_passwords_and_extra_keys(
        self,
    ) -> None:
        fmt = logging_mod.JSONFormatter()
        fake_jwt = _make_dummy_jwt("42", "sig456")
        fake_api_key = "-".join(("sk", "test", "999"))
        redis_val = _dummy_val("redis")
        fake_redis_uri = _make_dummy_uri(
            "redis", "default", redis_val, "localhost:6379/0"
        )
        bearer_val = " ".join(("Bearer", fake_jwt))
        auth_header = ": ".join(("Authorization", bearer_val))
        srv_val = _dummy_val("srv")
        srv_header = ": ".join((_SRV_HEADER_KEY, srv_val))
        inline_val = _dummy_val("inline")
        inline_pw = "=".join((_PW_KEY, inline_val))
        plain_val = _dummy_val("plain")
        auth_field_val = _dummy_val("authfield")
        cookie_val = "=".join(("session", "abc"))
        record = self._make_record(
            f"{auth_header} {srv_header} {inline_pw} {fake_redis_uri}",
            extra={
                _PW_KEY: plain_val,
                _API_KEY_FIELD: fake_api_key,
                _AUTH_KEY: auth_field_val,
                "headers": {
                    "Authorization": bearer_val,
                    "Cookie": cookie_val,
                    "X-Safe": "keep-me",
                },
                "safe_id": 123,
            },
        )
        line = fmt.format(record)
        assert fake_jwt not in line
        assert srv_val not in line
        assert inline_val not in line
        assert redis_val not in line
        assert plain_val not in line
        assert fake_api_key not in line
        assert auth_field_val not in line
        assert cookie_val not in line

        parsed = json.loads(line)
        assert parsed[_PW_KEY] == logging_mod.REDACTED
        assert parsed[_API_KEY_FIELD] == logging_mod.REDACTED
        assert parsed[_AUTH_KEY] == logging_mod.REDACTED
        assert parsed["headers"]["Authorization"] == logging_mod.REDACTED
        assert parsed["headers"]["Cookie"] == logging_mod.REDACTED
        assert parsed["headers"]["X-Safe"] == "keep-me"
        assert parsed["safe_id"] == 123

    def test_formatter_handles_non_serializable_nan_cycles_and_exceptions(self) -> None:
        fmt = logging_mod.JSONFormatter()
        cyclic_dict: dict[str, Any] = {"a": 1}
        cyclic_dict["self"] = cyclic_dict
        cyclic_list: list[Any] = [1]
        cyclic_list.append(cyclic_list)

        deep: dict[str, Any] = {}
        cur = deep
        for i in range(14):
            nxt: dict[str, Any] = {}
            cur[f"d{i}"] = nxt
            cur = nxt

        leak_val = _dummy_val("exc")
        try:
            leaked_pair = "=".join((_PW_KEY, leak_val))
            raise RuntimeError(f"DB failure {leaked_pair}")
        except RuntimeError:
            import sys

            exc_info = sys.exc_info()

        record = self._make_record(
            "Event with extras",
            extra={
                "request_id": UUID("12345678-1234-5678-1234-567812345678"),
                "dt": datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC),
                "day": date(2026, 2, 3),
                "path": Path("/var/log/app.log"),
                "dec": Decimal("9.99"),
                "nan_v": float("nan"),
                "finite_v": 2.5,
                "raw": b"bytes-val\xff",
                "broken": _BrokenStr(),
                "cyclic_dict": cyclic_dict,
                "cyclic_list": cyclic_list,
                "deep": deep,
                "none_v": None,
                "bool_v": False,
                "_private_ignored": "hidden",
            },
            exc_info=exc_info,
        )
        line = fmt.format(record)
        assert "\n" not in line
        assert leak_val not in line

        parsed = json.loads(line)
        assert parsed["request_id"] == "12345678-1234-5678-1234-567812345678"
        assert parsed["nan_v"] == "nan"
        assert parsed["finite_v"] == 2.5
        assert parsed["broken"] == "<unserializable>"
        assert parsed["cyclic_dict"]["self"] == "[CIRCULAR]"
        assert parsed["cyclic_list"][1] == "[CIRCULAR]"
        assert "_private_ignored" not in parsed
        assert "[MAX_DEPTH_EXCEEDED]" in line
        assert "RuntimeError" in parsed["exception"]
        assert logging_mod.REDACTED in parsed["exception"]

    def test_setup_logging_uses_strict_level_allowlist(self) -> None:
        logging_mod.setup_logging("debug")
        root = logging.getLogger()
        assert root.level == logging.DEBUG
        assert len(root.handlers) == 1
        assert isinstance(root.handlers[0].formatter, logging_mod.JSONFormatter)

        # Invalid or non-level attributes (like BASIC_FORMAT) must fall back to INFO
        logging_mod.setup_logging("BASIC_FORMAT")
        assert root.level == logging.INFO

        logging_mod.setup_logging("not_a_level")
        assert root.level == logging.INFO

        bad_level: Any = None
        logging_mod.setup_logging(bad_level)
        assert root.level == logging.INFO


class TestRound17CoreHardeningRegressions:
    """Regressions for Round 17 deep PR review findings (310-1 through 310-6)."""

    def test_bounded_memory_storage_thread_safe_and_enforces_max_keys(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        storage = rate_limit_mod.BoundedMemoryStorage(max_keys=50)
        errors: list[Exception] = []
        max_seen = 0

        def worker(tid: int) -> None:
            nonlocal max_seen
            try:
                for i in range(60):
                    storage.incr(f"k-{tid}-{i}", expiry=60)
                    cur = len(storage.storage)
                    if cur > max_seen:
                        max_seen = cur
            except Exception as exc:  # pragma: no cover - regression guard
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(worker, t) for t in range(8)]
            for fut in futs:
                fut.result()

        assert errors == []
        assert len(storage.storage) <= 50
        assert max_seen <= 50

    @pytest.mark.asyncio
    async def test_check_redis_rate_limit_preserves_count_on_post_incr_ttl_error(
        self,
    ) -> None:
        from redis.exceptions import TimeoutError as RedisTimeoutError

        class _FlakyTtlRedis:
            def __init__(self) -> None:
                self.count = 0

            async def incr(self, _key: str) -> int:
                self.count += 1
                return self.count

            async def ttl(self, _key: str) -> int:
                if self.count >= 3:
                    raise RedisTimeoutError("ttl timed out")
                return 60

            async def expire(self, _key: str, _window: int) -> bool:
                return True

        client = _FlakyTtlRedis()
        results = [
            await rate_limit_mod.check_redis_rate_limit(
                client, "r17-ttl-key", limit=2, window_seconds=60
            )
            for _ in range(3)
        ]
        assert results == [(True, 1), (True, 0), (False, 0)]

    def test_validate_limit_string_rejects_per_zero_window(self) -> None:
        with pytest.raises(ValueError, match="positive"):
            rate_limit_mod.validate_limit_string("10 per 0 minute")
        with pytest.raises(ValueError, match="positive"):
            rate_limit_mod.validate_limit_string("5 per 00 seconds")

    def test_json_dict_cookie_and_auth_redaction_preserves_trailing_context(
        self,
    ) -> None:
        json_pw = _dummy_val("jsonpw")
        dict_pw = _dummy_val("dictpw")
        api_key = "-".join(("sk", "live", "r17", "9999"))
        drf_tok = _dummy_val("drftok")
        sess_cookie = _dummy_val("sesscookie")
        bearer_tok = _dummy_val("btok")

        json_msg = f'Failed payload {{"password": "{json_pw}", "api_key": "{api_key}"}}'
        dict_msg = f"Dict repr {{'password': '{dict_pw}', 'token': '{drf_tok}'}}"
        hdr_msg = (
            f"Authorization: Token {drf_tok} X-API-Key: {api_key} "
            f"Cookie: theme=dark; session_id={sess_cookie}"
        )
        ctx_msg = f"Authorization: Bearer {bearer_tok} user_id=42 path=/api/v1/projects"

        fmt = logging_mod.JSONFormatter()
        for msg in (json_msg, dict_msg, hdr_msg, ctx_msg):
            rec = logging.LogRecord(
                name="test.r17",
                level=logging.INFO,
                pathname=__file__,
                lineno=1,
                msg=msg,
                args=(),
                exc_info=None,
            )
            logged = fmt.format(rec)
            err = errors_mod.ErrorResponse(
                error_code="BAD_REQUEST", message=msg
            ).model_dump_json()
            for secret in (json_pw, dict_pw, api_key, drf_tok, sess_cookie, bearer_tok):
                assert secret not in logged
                assert secret not in err

        ctx_rec = logging.LogRecord(
            name="test.r17",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg=ctx_msg,
            args=(),
            exc_info=None,
        )
        logged_ctx = json.loads(fmt.format(ctx_rec))["message"]
        assert "user_id=42 path=/api/v1/projects" in logged_ctx

    def test_security_handles_inf_exp_and_lone_surrogates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import base64
        import hashlib
        import hmac

        header_b64 = (
            base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}')
            .rstrip(b"=")
            .decode("ascii")
        )
        payload_b64 = (
            base64.urlsafe_b64encode(b'{"sub":"1","type":"access","exp":1e500}')
            .rstrip(b"=")
            .decode("ascii")
        )
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        sig = hmac.new(
            security_mod.settings.SECRET_KEY.encode("utf-8"),
            signing_input,
            hashlib.sha256,
        ).digest()
        sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
        inf_tok = f"{header_b64}.{payload_b64}.{sig_b64}"

        assert security_mod.verify_token(inf_tok) is None

        hashed = security_mod.hash_password("ValidPass123!")
        assert security_mod.verify_password("\ud800", hashed) is False
        monkeypatch.setattr(
            security_mod.settings, "EZC_SERVER_SECRET", "expected-secret"
        )
        assert security_mod.server_secret_matches("\ud800") is False
        monkeypatch.setattr(security_mod.settings, "EZC_SERVER_SECRET", "\ud800")
        assert security_mod.server_secret_matches("actual-secret") is False
