"""Structured JSON logging with log-injection and sensitive-data redaction."""

import json
import logging
import math
import re
import sys
from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

REDACTED = "[REDACTED]"
_MAX_EXTRA_DEPTH = 10

_LOG_LEVELS: dict[str, int] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")
_CONTROL_EXCEPT_NEWLINE_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]")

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

_STANDARD_RECORD_ATTRS: frozenset[str] = frozenset(
    logging.LogRecord(
        name="",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="",
        args=(),
        exc_info=None,
    ).__dict__.keys()
) | {"message", "asctime", "taskName"}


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


def _sanitize_str(value: str, *, allow_newlines: bool = False) -> str:
    cleaned = _ANSI_ESCAPE_RE.sub("", value)
    cleaned = _COOKIE_HEADER_RE.sub(_replace_secret, cleaned)
    cleaned = _AUTH_HEADER_RE.sub(_replace_secret, cleaned)
    cleaned = _SINGLE_HEADER_RE.sub(_replace_secret, cleaned)
    cleaned = _JWT_RE.sub(REDACTED, cleaned)
    cleaned = _AUTH_SCHEME_RE.sub(rf"\1 {REDACTED}", cleaned)
    cleaned = _URL_CRED_RE.sub(rf"\1{REDACTED}\3", cleaned)
    cleaned = _INLINE_SECRET_RE.sub(_replace_secret, cleaned)
    if allow_newlines:
        cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
        cleaned = _CONTROL_EXCEPT_NEWLINE_RE.sub(" ", cleaned)
        return cleaned
    return _CONTROL_CHAR_RE.sub(" ", cleaned)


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
    if _depth >= _MAX_EXTRA_DEPTH:
        return "[MAX_DEPTH_EXCEEDED]"

    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        return _sanitize_str(value)
    if isinstance(value, (bytes, bytearray)):
        return _sanitize_str(value.decode("utf-8", errors="replace"))
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (UUID, Path)):
        return _sanitize_str(str(value))
    if isinstance(value, Decimal):
        return str(value)

    seen = _seen if _seen is not None else set()

    if isinstance(value, Mapping):
        obj_id = id(value)
        if obj_id in seen:
            return "[CIRCULAR]"
        seen.add(obj_id)
        try:
            result: dict[str, Any] = {}
            for raw_k, raw_v in value.items():
                key_str = _sanitize_str(_safe_str(raw_k))
                if _is_sensitive_key(key_str):
                    result[key_str] = REDACTED
                else:
                    result[key_str] = _sanitize_value(
                        raw_v, _seen=seen, _depth=_depth + 1
                    )
            return result
        finally:
            seen.discard(obj_id)

    if isinstance(value, (list, tuple, set, frozenset)):
        obj_id = id(value)
        if obj_id in seen:
            return "[CIRCULAR]"
        seen.add(obj_id)
        try:
            return [
                _sanitize_value(item, _seen=seen, _depth=_depth + 1) for item in value
            ]
        finally:
            seen.discard(obj_id)

    return _sanitize_str(_safe_str(value))


class JSONFormatter(logging.Formatter):
    """Single-line JSON log formatter with CRLF/control-char and secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        log_data: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": _sanitize_str(str(record.levelname)),
            "logger": _sanitize_str(str(record.name)),
            "message": _sanitize_str(record.getMessage()),
        }
        if hasattr(record, "request_id"):
            log_data["request_id"] = _sanitize_value(getattr(record, "request_id"))

        for key, value in record.__dict__.items():
            if (
                key in _STANDARD_RECORD_ATTRS
                or key == "request_id"
                or key.startswith("_")
                or key in log_data
            ):
                continue
            safe_key = _sanitize_str(str(key))
            if not safe_key or safe_key in log_data:
                continue
            if _is_sensitive_key(safe_key):
                log_data[safe_key] = REDACTED
            else:
                log_data[safe_key] = _sanitize_value(value)

        if record.exc_info and record.exc_info[0] is not None:
            log_data["exception"] = _sanitize_str(
                self.formatException(record.exc_info), allow_newlines=True
            )

        return json.dumps(log_data, allow_nan=False, default=_safe_str)


def setup_logging(level: str = "INFO") -> None:
    """Configure root JSON logging to stdout with an explicit level allowlist."""
    resolved_level = (
        _LOG_LEVELS.get(level.strip().upper(), logging.INFO)
        if isinstance(level, str)
        else logging.INFO
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JSONFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(resolved_level)
