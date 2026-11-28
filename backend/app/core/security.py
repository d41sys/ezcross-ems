import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
from jose import jwt  # type: ignore[import-untyped]

from app.core.config import settings

# Pin to HS256 only — explicitly reject "none" and asymmetric algorithms.
# python-jose honours this list strictly; any token signed with another
# algorithm (including "none") will raise JWTError and return None.
ALGORITHM = "HS256"
_ALLOWED_ALGORITHMS = [ALGORITHM]


def create_access_token(
    subject: str | int, expires_delta: timedelta | None = None
) -> str:
    if expires_delta is None:
        expires_delta = timedelta(hours=settings.ACCESS_TOKEN_EXPIRE_HOURS)
    expire = datetime.now(UTC) + expires_delta
    payload: dict[str, Any] = {"sub": str(subject), "exp": expire}
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)  # type: ignore[no-any-return]


def verify_token(token: str) -> str | None:
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=_ALLOWED_ALGORITHMS,
            options={"require": ["exp", "sub"]},
        )
        return str(payload["sub"])
    except Exception:
        return None


def server_secret_matches(candidate: str | None) -> bool:
    """True when ``candidate`` equals the configured ezc-server shared secret."""
    expected = settings.EZC_SERVER_SECRET
    if not expected or not candidate:
        return False
    return secrets.compare_digest(candidate, expected)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())
