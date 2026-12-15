"""Security utilities: JWT issuance/verification, shared-secret check, and bcrypt hashing."""

import hashlib
import math
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
from jose import JWTError, jwt  # type: ignore[import-untyped]

from app.core.config import settings

# Pin to HS256 only — explicitly reject "none" and asymmetric algorithms.
# Tuple prevents accidental runtime mutation of the allowlist.
ALGORITHM = "HS256"
_ALLOWED_ALGORITHMS: tuple[str, ...] = (ALGORITHM,)

TOKEN_TYPE_ACCESS = "access"
TOKEN_TYPE_REFRESH = "refresh"
PAT_PREFIX = "ezc_pat_"

# Guard against DoS from oversized JWTs or passwords (bcrypt hard limit is 72 bytes).
MAX_TOKEN_LENGTH = 8192
MAX_PASSWORD_BYTES = 72


def _has_control_or_whitespace(value: str) -> bool:
    return any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _is_valid_numeric_claim(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _require_secret_key() -> str:
    secret_key = settings.SECRET_KEY
    if not isinstance(secret_key, str) or not secret_key.strip():
        raise ValueError("SECRET_KEY must be configured as a non-empty string")
    return secret_key


def _normalize_subject(subject: str | int) -> str:
    if isinstance(subject, bool):
        raise ValueError("Token subject must not be a boolean")
    if isinstance(subject, int):
        if subject <= 0:
            raise ValueError("Token subject ID must be a positive integer")
        return str(subject)
    if isinstance(subject, str):
        if not subject or _has_control_or_whitespace(subject):
            raise ValueError(
                "Token subject must be non-empty without whitespace or control characters"
            )
        if subject.startswith("+") or (
            subject.startswith("-") and subject[1:].isdigit()
        ):
            raise ValueError("Token subject ID must be positive")
        if subject.isdigit() and int(subject) <= 0:
            raise ValueError("Token subject ID must be positive")
        return subject
    raise ValueError("Token subject must be a positive integer or non-empty string")


def create_access_token(
    subject: str | int,
    expires_delta: timedelta | None = None,
    *,
    token_type: str = TOKEN_TYPE_ACCESS,
) -> str:
    """Create a signed HS256 JWT for ``subject`` with strict claim validation."""
    normalized_sub = _normalize_subject(subject)
    if (
        not isinstance(token_type, str)
        or not token_type
        or _has_control_or_whitespace(token_type)
    ):
        raise ValueError("token_type must be a non-empty string without whitespace")

    secret_key = _require_secret_key()

    if expires_delta is None:
        expire_hours = settings.ACCESS_TOKEN_EXPIRE_HOURS
        if not _is_valid_numeric_claim(expire_hours) or expire_hours <= 0:
            raise ValueError("ACCESS_TOKEN_EXPIRE_HOURS must be a positive number")
        expires_delta = timedelta(hours=expire_hours)
    elif not isinstance(expires_delta, timedelta) or expires_delta.total_seconds() <= 0:
        raise ValueError("expires_delta must be a positive timedelta")

    now = datetime.now(UTC)
    expire = now + expires_delta
    payload: dict[str, Any] = {
        "sub": normalized_sub,
        "exp": expire,
        "iat": now,
        "nbf": now,
        "type": token_type,
    }
    return str(jwt.encode(payload, secret_key, algorithm=ALGORITHM))


def verify_token(token: str, *, expected_type: str = TOKEN_TYPE_ACCESS) -> str | None:
    """Verify a signed HS256 JWT and return its subject, or ``None`` if invalid."""
    if (
        not isinstance(token, str)
        or not token
        or len(token) > MAX_TOKEN_LENGTH
        or _has_control_or_whitespace(token)
    ):
        return None
    if (
        not isinstance(expected_type, str)
        or not expected_type
        or _has_control_or_whitespace(expected_type)
    ):
        return None

    secret_key = settings.SECRET_KEY
    if not isinstance(secret_key, str) or not secret_key.strip():
        return None

    try:
        header = jwt.get_unverified_header(token)
        if not isinstance(header, dict) or header.get("alg") != ALGORITHM:
            return None

        # python-jose requires require_exp / require_sub booleans (not PyJWT's "require" list).
        payload = jwt.decode(
            token,
            secret_key,
            algorithms=_ALLOWED_ALGORITHMS,
            options={
                "verify_signature": True,
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iat": True,
                "verify_sub": True,
                "require_exp": True,
                "require_sub": True,
            },
        )
    except (JWTError, ValueError, TypeError, OverflowError, UnicodeEncodeError):
        return None

    if not isinstance(payload, dict):
        return None

    if not _is_valid_numeric_claim(payload.get("exp")):
        return None
    for time_claim in ("nbf", "iat"):
        if time_claim in payload and not _is_valid_numeric_claim(payload[time_claim]):
            return None

    token_type = payload.get("type")
    if not isinstance(token_type, str):
        return None
    try:
        if not secrets.compare_digest(
            token_type.encode("utf-8"), expected_type.encode("utf-8")
        ):
            return None
    except UnicodeEncodeError:
        return None

    raw_sub = payload.get("sub")
    if not isinstance(raw_sub, str):
        return None
    try:
        return _normalize_subject(raw_sub)
    except ValueError:
        return None


def hash_pat_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest of a raw personal access token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def server_secret_matches(candidate: str | None) -> bool:
    """True when ``candidate`` equals the configured ezc-server shared secret."""
    expected = settings.EZC_SERVER_SECRET
    if not isinstance(expected, str) or not expected.strip():
        return False
    if not isinstance(candidate, str) or not candidate:
        return False
    # Compare UTF-8 bytes so non-ASCII inputs never raise TypeError; reject lone surrogates.
    try:
        return secrets.compare_digest(
            candidate.encode("utf-8"), expected.encode("utf-8")
        )
    except UnicodeEncodeError:
        return False


def hash_password(password: str) -> str:
    """Hash a password with bcrypt after validating length and encoding bounds."""
    if not isinstance(password, str) or not password:
        raise ValueError("Password must be a non-empty string")
    if "\x00" in password:
        raise ValueError("Password must not contain NUL bytes")
    if len(password) > MAX_PASSWORD_BYTES:
        raise ValueError(
            f"Password must not exceed {MAX_PASSWORD_BYTES} bytes for bcrypt"
        )
    encoded = password.encode("utf-8")
    if len(encoded) > MAX_PASSWORD_BYTES:
        raise ValueError(
            f"Password must not exceed {MAX_PASSWORD_BYTES} UTF-8 bytes for bcrypt"
        )
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Verify ``plain`` against a bcrypt ``hashed`` string without raising on bad input."""
    if not isinstance(plain, str) or not isinstance(hashed, str):
        return False
    if not plain or not hashed or "\x00" in plain or "\x00" in hashed:
        return False
    if len(plain) > MAX_PASSWORD_BYTES:
        return False
    try:
        plain_bytes = plain.encode("utf-8")
        if len(plain_bytes) > MAX_PASSWORD_BYTES:
            return False
        return bcrypt.checkpw(plain_bytes, hashed.encode("utf-8"))
    except (ValueError, UnicodeEncodeError):
        return False
