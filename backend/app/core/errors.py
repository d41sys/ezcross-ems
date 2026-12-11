"""Structured error responses for consistent, safe API error handling."""

import math
import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from http import HTTPStatus
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import BaseModel, field_validator

REDACTED = "[REDACTED]"
_MAX_DETAIL_DEPTH = 10

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]+\b")
_COOKIE_SEGMENT = (
    r"""(?:[^\s;,'"\r\n)}\]]|"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*')+"""
)
_COOKIE_HEADER_RE = re.compile(
    rf"""(?i)(?P<prefix>(?:(?P<kq>["'])(?:Cookie|Set-Cookie)(?P=kq)|\b(?:Cookie|Set-Cookie)\b)[ \t]*[=:][ \t]*)"""
    rf"""(?:(?P<dq>"(?:\\.|[^"\\\r\n])*")|(?P<sq>'(?:\\.|[^'\\\r\n])*')|"""
    rf"""(?!\[REDACTED\]){_COOKIE_SEGMENT}(?:[ \t]*;[ \t]*{_COOKIE_SEGMENT})*;?)"""
)
_AUTH_PARAM_SEGMENT = (
    r"""(?:[^\s,;'"\r\n)}\]]|"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*')+"""
)
_AUTH_KV_PARAM = r"""[A-Za-z_][A-Za-z0-9_.-]*=(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[^\s,;'"\r\n)}\]]+)"""
_AUTH_HEADER_RE = re.compile(
    rf"""(?i)(?P<prefix>(?:(?P<kq>["'])(?:Proxy-Authorization|Authorization)(?P=kq)|\b(?:Proxy-Authorization|Authorization)\b)[ \t]*[=:][ \t]*)"""
    rf"""(?:(?P<dq>"(?:\\.|[^"\\\r\n])*")|(?P<sq>'(?:\\.|[^'\\\r\n])*')|"""
    rf"""(?!\[REDACTED\])(?:"""
    rf"""(?:Digest|OAuth|AWS4-HMAC-SHA256|Hawk|MAC|SCRAM-SHA-256)[ \t]+{_AUTH_PARAM_SEGMENT}(?:[ \t]*,[ \t]*{_AUTH_PARAM_SEGMENT})*|"""
    rf"""[A-Za-z][A-Za-z0-9_-]*[ \t]+{_AUTH_KV_PARAM}(?:[ \t]*,[ \t]*{_AUTH_KV_PARAM})+|"""
    rf"""[A-Za-z][A-Za-z0-9_-]*[ \t]+(?![A-Za-z_][A-Za-z0-9_.-]*=[^=\s]|[A-Za-z][A-Za-z0-9_-]*:(?:[ \t]|$))"""
    rf"""(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[^\s,;'"\r\n)}}\]]+)|"""
    rf"""[^\s,;'"\r\n)}}\]]+))"""
)
_SINGLE_HEADER_RE = re.compile(
    r"""(?i)(?P<prefix>(?:(?P<kq>["'])(?:X-API-Key|X-EZC-Server-Secret)(?P=kq)|\b(?:X-API-Key|X-EZC-Server-Secret)\b)[ \t]*[=:][ \t]*)"""
    r"""(?:(?P<dq>"(?:\\.|[^"\\\r\n])*")|(?P<sq>'(?:\\.|[^'\\\r\n])*')|(?!\[REDACTED\])[^\s,;'"\r\n)}\]]+)"""
)
_AUTH_SCHEME_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")
_URL_CRED_RE = re.compile(r"(://[^/\s:@]+:)([^/\s@]+)(@)")
_INLINE_SECRET_KEYS = (
    r"(?:(?:[A-Za-z0-9_-]*[_-])?(?:password|passwd|pwd|secret|token|"
    r"api[_-]?key|access[_-]?token|refresh[_-]?token|private[_-]?key|"
    r"client[_-]?secret|session[_-]?id|access[_-]?key|credential|"
    r"database[_-]?url|connection[_-]?string|dsn)"
    r"|[A-Za-z0-9]+(?:password|passwd|secret|token|apikey|accesstoken|"
    r"refreshtoken|privatekey|clientsecret|sessionid|accesskey))"
)
# Bare keys use lookbehinds instead of a consumed prefix so scanning stays linear.
_BARE_SECRET_KEYS = (
    r"(?:(?:\b|(?<=[_-]))(?:password|passwd|pwd|secret|token|"
    r"api[_-]?key|access[_-]?token|refresh[_-]?token|private[_-]?key|"
    r"client[_-]?secret|session[_-]?id|access[_-]?key|credential|"
    r"database[_-]?url|connection[_-]?string|dsn)"
    r"|(?<=[A-Za-z0-9])(?:password|passwd|secret|token|apikey|accesstoken|"
    r"refreshtoken|privatekey|clientsecret|sessionid|accesskey))"
)
_INLINE_SECRET_RE = re.compile(
    rf"""(?i)(?P<prefix>(?:(?P<kq>["']){_INLINE_SECRET_KEYS}(?P=kq)|{_BARE_SECRET_KEYS}\b)[ \t]*[=:][ \t]*)"""
    r"""(?:(?P<dq>"(?:\\.|[^"\\\r\n])*")|(?P<sq>'(?:\\.|[^'\\\r\n])*')|(?!\[REDACTED\])[^\s,;'"\r\n)}\]]+)"""
)

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "access_key",
    "session_id",
    "jwt",
    "bearer",
    "dsn",
    "database_url",
    "connection_string",
)


def _is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower().replace("-", "_")
    if normalized == "auth":
        return True
    return any(tok in normalized for tok in _SENSITIVE_KEY_TOKENS)


def _replace_secret(match: re.Match[str]) -> str:
    prefix = match.group("prefix")
    if match.group("dq") is not None:
        return f'{prefix}"{REDACTED}"'
    if match.group("sq") is not None:
        return f"{prefix}'{REDACTED}'"
    return f"{prefix}{REDACTED}"


def _redact_text(text: str) -> str:
    cleaned = _ANSI_ESCAPE_RE.sub("", text)
    cleaned = _COOKIE_HEADER_RE.sub(_replace_secret, cleaned)
    cleaned = _AUTH_HEADER_RE.sub(_replace_secret, cleaned)
    cleaned = _SINGLE_HEADER_RE.sub(_replace_secret, cleaned)
    cleaned = _JWT_RE.sub(REDACTED, cleaned)
    cleaned = _AUTH_SCHEME_RE.sub(rf"\1 {REDACTED}", cleaned)
    cleaned = _URL_CRED_RE.sub(rf"\1{REDACTED}\3", cleaned)
    cleaned = _INLINE_SECRET_RE.sub(_replace_secret, cleaned)
    cleaned = _CONTROL_CHAR_RE.sub(" ", cleaned)
    return cleaned


def _safe_str(value: Any) -> str:
    try:
        return str(value)
    except Exception:
        return "<unserializable>"


def _sanitize_value(
    value: Any,
    *,
    _seen: set[int] | None = None,
    _depth: int = 0,
) -> Any:
    if _depth >= _MAX_DETAIL_DEPTH:
        return "[MAX_DEPTH_EXCEEDED]"

    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, (bytes, bytearray)):
        return _redact_text(value.decode("utf-8", errors="replace"))
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (UUID, Path)):
        return _redact_text(str(value))
    if isinstance(value, Decimal):
        return str(value)

    seen = _seen if _seen is not None else set()

    if isinstance(value, Mapping):
        obj_id = id(value)
        if obj_id in seen:
            return "[CIRCULAR]"
        seen.add(obj_id)
        try:
            sanitized_dict: dict[str, Any] = {}
            for raw_k, raw_v in value.items():
                key_str = _redact_text(_safe_str(raw_k))
                if _is_sensitive_key(key_str):
                    sanitized_dict[key_str] = REDACTED
                else:
                    sanitized_dict[key_str] = _sanitize_value(
                        raw_v, _seen=seen, _depth=_depth + 1
                    )
            return sanitized_dict
        finally:
            seen.discard(obj_id)

    if isinstance(value, (list, tuple, set, frozenset)):
        obj_id = id(value)
        if obj_id in seen:
            return "[CIRCULAR]"
        seen.add(obj_id)
        try:
            items = list(value)
            return [
                _sanitize_value(item, _seen=seen, _depth=_depth + 1) for item in items
            ]
        finally:
            seen.discard(obj_id)

    return _redact_text(_safe_str(value))


def _validate_error_status_code(status_code: int) -> int:
    if (
        isinstance(status_code, bool)
        or not isinstance(status_code, int)
        or not (400 <= status_code <= 599)
    ):
        raise ValueError(
            f"HTTP error status_code must be an integer between 400 and 599, got {status_code!r}"
        )
    return status_code


class ErrorResponse(BaseModel):
    """Standardized, JSON-safe and secret-redacted error response body."""

    error_code: str
    message: str
    details: dict[str, object] | None = None

    @field_validator("error_code")
    @classmethod
    def _validate_error_code(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned or any(
            ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned
        ):
            raise ValueError(
                "error_code must be a non-empty string without whitespace or control characters"
            )
        return cleaned

    @field_validator("message")
    @classmethod
    def _validate_message(cls, v: str) -> str:
        cleaned = _redact_text(v).strip()
        if not cleaned:
            raise ValueError("message must be a non-empty string")
        return cleaned

    @field_validator("details", mode="before")
    @classmethod
    def _validate_details(cls, v: Any) -> dict[str, object] | None:
        if v is None:
            return None
        if not isinstance(v, Mapping):
            raise ValueError("details must be a mapping or None")
        sanitized = _sanitize_value(v)
        assert isinstance(sanitized, dict)
        return sanitized

    def to_rfc7807(
        self,
        status_code: int,
        *,
        title: str | None = None,
        type_uri: str | None = None,
        instance: str | None = None,
    ) -> dict[str, object]:
        """Serialize this error as an RFC 7807 Problem Details JSON object."""
        validated_status = _validate_error_status_code(status_code)
        if title is not None:
            resolved_title = _redact_text(title).strip() or "Error"
        else:
            try:
                resolved_title = HTTPStatus(validated_status).phrase
            except ValueError:
                resolved_title = "Error"

        resolved_type = (
            _redact_text(type_uri).strip()
            if type_uri is not None and type_uri.strip()
            else f"urn:ezcross:error:{self.error_code.lower()}"
        )
        payload: dict[str, object] = {
            "type": resolved_type,
            "title": resolved_title,
            "status": validated_status,
            "detail": self.message,
            "error_code": self.error_code,
        }
        if instance is not None:
            cleaned_instance = _redact_text(instance).strip()
            if cleaned_instance:
                payload["instance"] = cleaned_instance
        if self.details is not None:
            payload["details"] = self.details
        return payload


# ── Error codes ──────────────────────────────────────────────
# Auth
AUTH_INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS"
AUTH_TOKEN_EXPIRED = "AUTH_TOKEN_EXPIRED"
AUTH_FORBIDDEN = "AUTH_FORBIDDEN"

# Projects
PROJECT_NOT_FOUND = "PROJECT_NOT_FOUND"
PROJECT_ACCESS_DENIED = "PROJECT_ACCESS_DENIED"

# Buildings
BUILDING_NOT_FOUND = "BUILDING_NOT_FOUND"

# Assets
ASSET_NOT_FOUND = "ASSET_NOT_FOUND"
INVALID_ASSET_TYPE = "INVALID_ASSET_TYPE"

# Scenarios
SCENARIO_NOT_FOUND = "SCENARIO_NOT_FOUND"
SCENARIO_NO_RESULTS = "SCENARIO_NO_RESULTS"

# General
VALIDATION_ERROR = "VALIDATION_ERROR"
NOT_FOUND = "NOT_FOUND"
INTERNAL_ERROR = "INTERNAL_ERROR"


def api_error(
    status_code: int,
    error_code: str,
    message: str,
    details: dict[str, object] | None = None,
) -> HTTPException:
    """Create an HTTPException with a structured, redacted, JSON-safe error body."""
    validated_status = _validate_error_status_code(status_code)
    body = ErrorResponse(
        error_code=error_code,
        message=message,
        details=details,
    )
    return HTTPException(
        status_code=validated_status,
        detail=body.model_dump(),
    )


def not_found(resource: str, resource_id: int | str) -> HTTPException:
    """Shortcut for 404 errors."""
    if not isinstance(resource, str) or not resource.strip():
        raise ValueError("resource must be a non-empty string")
    if isinstance(resource_id, bool) or not isinstance(resource_id, (int, str)):
        raise ValueError("resource_id must be an int or str (not bool)")

    clean_resource = _redact_text(resource).strip()
    if not clean_resource:
        raise ValueError("resource must be a non-empty string")
    clean_id = (
        _redact_text(resource_id).strip()
        if isinstance(resource_id, str)
        else str(resource_id)
    )
    if not clean_id:
        raise ValueError("resource_id must not be empty")

    code_map: dict[str, str] = {
        "project": PROJECT_NOT_FOUND,
        "building": BUILDING_NOT_FOUND,
        "asset": ASSET_NOT_FOUND,
        "scenario": SCENARIO_NOT_FOUND,
    }
    return api_error(
        status_code=status.HTTP_404_NOT_FOUND,
        error_code=code_map.get(clean_resource.lower(), NOT_FOUND),
        message=f"{clean_resource.capitalize()} {clean_id} not found",
    )


def forbidden(message: str = "Access denied") -> HTTPException:
    """Shortcut for 403 errors."""
    safe_message = (
        _redact_text(message).strip()
        if isinstance(message, str) and message.strip()
        else "Access denied"
    )
    if not safe_message:
        safe_message = "Access denied"
    return api_error(
        status_code=status.HTTP_403_FORBIDDEN,
        error_code=AUTH_FORBIDDEN,
        message=safe_message,
    )
