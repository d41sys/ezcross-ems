"""Repository for user account persistence and lookup."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


def _normalize_email(email: str) -> str:
    """Strip surrounding whitespace and lowercase email addresses consistently."""
    return email.strip().lower()


def _is_plausible_email(normalized_email: str) -> bool:
    """Check basic ``local@domain`` structure without whitespace."""
    if not normalized_email or any(ch.isspace() for ch in normalized_email):
        return False
    parts = normalized_email.split("@")
    return len(parts) == 2 and bool(parts[0]) and bool(parts[1])


async def get_user_by_email(db: AsyncSession, email: str) -> User | None:
    """Look up a user by normalized email address (case-insensitive)."""
    normalized_email = _normalize_email(email)
    if not normalized_email:
        return None
    result = await db.execute(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    return result.scalar_one_or_none()


async def get_user_by_id(db: AsyncSession, user_id: int) -> User | None:
    """Look up a user by positive primary key."""
    if user_id <= 0:
        return None
    result = await db.execute(select(User).where(User.id == user_id))
    return result.scalar_one_or_none()


async def get_users_by_ids(db: AsyncSession, user_ids: Sequence[int]) -> list[User]:
    """Fetch multiple users by ID, short-circuiting on empty input."""
    valid_ids = list(dict.fromkeys(uid for uid in user_ids if uid > 0))
    if not valid_ids:
        return []
    result = await db.execute(
        select(User).where(User.id.in_(valid_ids)).order_by(User.id.asc())
    )
    return list(result.scalars().all())


async def create_user(
    db: AsyncSession, email: str, password_hash: str, name: str
) -> User:
    """Create a user with normalized email/name and non-empty credential checks."""
    normalized_email = _normalize_email(email)
    if not _is_plausible_email(normalized_email):
        raise ValueError("Invalid email address")
    if not password_hash or not password_hash.strip():
        raise ValueError("password_hash must not be empty")
    normalized_name = name.strip()
    if not normalized_name:
        raise ValueError("name must not be empty")

    user = User(
        email=normalized_email,
        password_hash=password_hash,
        name=normalized_name,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user
