"""Seed script — run with: python -m app.seed"""

import asyncio

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.security import hash_password
from app.models.enums import Country, Role
from app.models.user import User


async def seed() -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.email == "demo@digires.eu"))
        if result.scalar_one_or_none() is None:
            db.add(
                User(
                    email="demo@digires.eu",
                    password_hash=hash_password("demo1234"),
                    name="Demo User",
                    role=Role.PROSUMER,
                    country=Country.NL,
                )
            )
        await db.commit()
        print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(seed())
