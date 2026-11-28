from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import InviteStatus, WorkspaceRole
from app.models.workspace import Workspace, WorkspaceInvite, WorkspaceMember


async def get_by_id(db: AsyncSession, workspace_id: int) -> Workspace | None:
    result = await db.execute(select(Workspace).where(Workspace.id == workspace_id))
    return result.scalar_one_or_none()


async def get_by_slug(db: AsyncSession, slug: str) -> Workspace | None:
    result = await db.execute(select(Workspace).where(Workspace.slug == slug))
    return result.scalar_one_or_none()


async def list_for_user(db: AsyncSession, user_id: int) -> list[Workspace]:
    result = await db.execute(
        select(Workspace)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user_id)
    )
    return list(result.scalars().all())


async def create(
    db: AsyncSession, name: str, slug: str, description: str | None, owner_id: int
) -> Workspace:
    workspace = Workspace(
        name=name, slug=slug, description=description, owner_id=owner_id
    )
    db.add(workspace)
    await db.flush()  # get the ID before adding member

    member = WorkspaceMember(
        workspace_id=workspace.id,
        user_id=owner_id,
        role=WorkspaceRole.OWNER,
    )
    db.add(member)
    await db.commit()
    await db.refresh(workspace)
    return workspace


async def update(
    db: AsyncSession, workspace: Workspace, name: str | None, description: str | None
) -> Workspace:
    if name is not None:
        workspace.name = name
    if description is not None:
        workspace.description = description
    await db.commit()
    await db.refresh(workspace)
    return workspace


async def delete(db: AsyncSession, workspace: Workspace) -> None:
    await db.delete(workspace)
    await db.commit()


async def get_member(
    db: AsyncSession, workspace_id: int, user_id: int
) -> WorkspaceMember | None:
    result = await db.execute(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def list_members(db: AsyncSession, workspace_id: int) -> list[WorkspaceMember]:
    result = await db.execute(
        select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id)
    )
    return list(result.scalars().all())


async def count_members_by_role(
    db: AsyncSession, workspace_id: int, role: WorkspaceRole
) -> int:
    result = await db.execute(
        select(func.count(WorkspaceMember.id)).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.role == role,
        )
    )
    return int(result.scalar_one())


async def add_member(
    db: AsyncSession, workspace_id: int, user_id: int, role: WorkspaceRole
) -> WorkspaceMember:
    member = WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role=role)
    db.add(member)
    await db.commit()
    await db.refresh(member)
    return member


async def update_member_role(
    db: AsyncSession, member: WorkspaceMember, role: WorkspaceRole
) -> WorkspaceMember:
    member.role = role
    await db.commit()
    await db.refresh(member)
    return member


async def remove_member(db: AsyncSession, member: WorkspaceMember) -> None:
    await db.delete(member)
    await db.commit()


async def create_invite(
    db: AsyncSession,
    workspace_id: int,
    email: str,
    role: WorkspaceRole,
    invited_by: int,
    token: str,
    expires_at: datetime,
) -> WorkspaceInvite:
    invite = WorkspaceInvite(
        workspace_id=workspace_id,
        email=email,
        role=role,
        invited_by=invited_by,
        token=token,
        expires_at=expires_at,
    )
    db.add(invite)
    await db.commit()
    await db.refresh(invite)
    return invite


async def get_invite_by_token(db: AsyncSession, token: str) -> WorkspaceInvite | None:
    result = await db.execute(
        select(WorkspaceInvite).where(WorkspaceInvite.token == token)
    )
    return result.scalar_one_or_none()


async def get_invite_by_id(db: AsyncSession, invite_id: int) -> WorkspaceInvite | None:
    result = await db.execute(
        select(WorkspaceInvite).where(WorkspaceInvite.id == invite_id)
    )
    return result.scalar_one_or_none()


async def list_invites(db: AsyncSession, workspace_id: int) -> list[WorkspaceInvite]:
    result = await db.execute(
        select(WorkspaceInvite).where(
            WorkspaceInvite.workspace_id == workspace_id,
            WorkspaceInvite.status == InviteStatus.PENDING,
        )
    )
    return list(result.scalars().all())


async def update_invite_status(
    db: AsyncSession, invite: WorkspaceInvite, status: InviteStatus
) -> WorkspaceInvite:
    invite.status = status
    await db.commit()
    await db.refresh(invite)
    return invite


async def delete_invite(db: AsyncSession, invite: WorkspaceInvite) -> None:
    await db.delete(invite)
    await db.commit()
