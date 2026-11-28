"""
One-time migration: create personal workspaces for all existing users,
assign environments to those workspaces.

Run ONCE after applying the Alembic schema migration:
  cd backend && python scripts/migrate_to_workspaces.py
"""

import asyncio
import os
import sys

# Make sure the app package is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.enums import WorkspaceRole
from app.models.environment import Environment
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


async def migrate(db: AsyncSession) -> None:
    """Create personal workspaces for every user that does not yet have one."""
    # Fetch all users
    users_result = await db.execute(select(User))
    users = list(users_result.scalars().all())
    print(f"Found {len(users)} users to process")

    for user in users:
        slug = f"{user.id}-personal"

        # Check if personal workspace already exists
        existing = await db.execute(select(Workspace).where(Workspace.slug == slug))
        workspace = existing.scalar_one_or_none()

        if workspace is None:
            # Create personal workspace
            workspace = Workspace(
                name=f"{user.name}'s Workspace",
                slug=slug,
                description=None,
                owner_id=user.id,
            )
            db.add(workspace)
            await db.flush()

            # Add user as OWNER
            member = WorkspaceMember(
                workspace_id=workspace.id,
                user_id=user.id,
                role=WorkspaceRole.OWNER,
            )
            db.add(member)
            await db.flush()
            print(
                f"  Created workspace '{workspace.name}' "
                f"(slug={slug}) for user {user.id}"
            )
        else:
            # Ensure user is a member
            member_result = await db.execute(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace.id,
                    WorkspaceMember.user_id == user.id,
                )
            )
            existing_member = member_result.scalar_one_or_none()
            if existing_member is None:
                member = WorkspaceMember(
                    workspace_id=workspace.id,
                    user_id=user.id,
                    role=WorkspaceRole.OWNER,
                )
                db.add(member)
                await db.flush()
            print(f"  Workspace already exists for user {user.id}, skipping creation")

        # Assign user's orphaned environments directly to their personal workspace.
        envs_result = await db.execute(
            select(Environment).where(
                Environment.user_id == user.id,
                Environment.workspace_id.is_(None),
            )
        )
        orphaned_envs = list(envs_result.scalars().all())
        if orphaned_envs:
            for env in orphaned_envs:
                env.workspace_id = workspace.id
            print(
                f"  Assigned {len(orphaned_envs)} environment(s) to personal workspace"
            )

    await db.commit()
    print("Migration complete!")


async def main() -> None:
    engine = create_async_engine(settings.DATABASE_URL, echo=False)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    async with SessionLocal() as session:
        await migrate(session)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
