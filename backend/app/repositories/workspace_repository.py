from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import InviteStatus, WorkspaceRole
from app.models.workspace import Workspace, WorkspaceInvite, WorkspaceMember

MAX_PAGE_LIMIT = 1000
_MAX_STRING_LENGTH = 255


def _validate_non_empty_text(value: str, *, field_name: str) -> str:
    """Strip and validate a required bounded text column."""
    cleaned = value.strip()
    if not cleaned or len(cleaned) > _MAX_STRING_LENGTH:
        raise ValueError(
            f"{field_name} must be 1..{_MAX_STRING_LENGTH} non-whitespace characters"
        )
    return cleaned


async def get_by_id(
    db: AsyncSession,
    workspace_id: int,
    *,
    user_id: int | None = None,
) -> Workspace | None:
    """Fetch a workspace by ID, optionally restricted to a specific member user."""
    stmt = select(Workspace).where(Workspace.id == workspace_id)
    if user_id is not None:
        stmt = stmt.join(
            WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id
        ).where(WorkspaceMember.user_id == user_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_by_slug(db: AsyncSession, slug: str) -> Workspace | None:
    """Fetch a workspace by slug, short-circuiting blank values."""
    cleaned_slug = slug.strip()
    if not cleaned_slug:
        return None
    result = await db.execute(select(Workspace).where(Workspace.slug == cleaned_slug))
    return result.scalar_one_or_none()


async def list_for_user(
    db: AsyncSession,
    user_id: int,
    *,
    skip: int = 0,
    limit: int | None = None,
) -> list[Workspace]:
    """List workspaces a user belongs to in deterministic order."""
    stmt = (
        select(Workspace)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user_id)
        .order_by(Workspace.id)
        .offset(max(0, skip))
    )
    if limit is not None:
        stmt = stmt.limit(max(1, min(limit, MAX_PAGE_LIMIT)))
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_home_workspace_id(db: AsyncSession, user_id: int) -> int | None:
    """Return the user's own workspace, or the first joined one if they own none.

    Joining another workspace never changes the answer for a user who owns one.
    """
    stmt = (
        select(Workspace.id)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user_id)
        .order_by((Workspace.owner_id == user_id).desc(), Workspace.id)
        .limit(1)
    )
    return await db.scalar(stmt)


async def create(
    db: AsyncSession, name: str, slug: str, description: str | None, owner_id: int
) -> Workspace:
    """Create a workspace and its initial OWNER membership atomically."""
    cleaned_name = _validate_non_empty_text(name, field_name="name")
    cleaned_slug = _validate_non_empty_text(slug, field_name="slug")

    workspace = Workspace(
        name=cleaned_name,
        slug=cleaned_slug,
        description=description,
        owner_id=owner_id,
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
    """Update workspace display attributes."""
    if name is not None:
        workspace.name = _validate_non_empty_text(name, field_name="name")
    if description is not None:
        workspace.description = description
    await db.commit()
    await db.refresh(workspace)
    return workspace


async def delete(db: AsyncSession, workspace: Workspace) -> None:
    """Delete a workspace and commit the transaction."""
    await db.delete(workspace)
    await db.commit()


async def get_member(
    db: AsyncSession, workspace_id: int, user_id: int
) -> WorkspaceMember | None:
    """Fetch a workspace membership row by (workspace_id, user_id)."""
    result = await db.execute(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def list_members(
    db: AsyncSession,
    workspace_id: int,
    *,
    skip: int = 0,
    limit: int | None = None,
) -> list[WorkspaceMember]:
    """List members of a workspace in deterministic order."""
    stmt = (
        select(WorkspaceMember)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.joined_at, WorkspaceMember.id)
        .offset(max(0, skip))
    )
    if limit is not None:
        stmt = stmt.limit(max(1, min(limit, MAX_PAGE_LIMIT)))
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def count_members_by_role(
    db: AsyncSession, workspace_id: int, role: WorkspaceRole
) -> int:
    """Count members with a specific role inside a workspace."""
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
    """Add a user to a workspace with the given role."""
    member = WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role=role)
    db.add(member)
    await db.commit()
    await db.refresh(member)
    return member


async def update_member_role(
    db: AsyncSession, member: WorkspaceMember, role: WorkspaceRole
) -> WorkspaceMember:
    """Update a workspace member's role."""
    member.role = role
    await db.commit()
    await db.refresh(member)
    return member


async def remove_member(db: AsyncSession, member: WorkspaceMember) -> None:
    """Remove a member from a workspace."""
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
    """Create a workspace invitation with validated fields and UTC expiration."""
    cleaned_email = _validate_non_empty_text(email, field_name="email")
    cleaned_token = _validate_non_empty_text(token, field_name="token")
    aware_expires_at = (
        expires_at.replace(tzinfo=UTC) if expires_at.tzinfo is None else expires_at
    )

    invite = WorkspaceInvite(
        workspace_id=workspace_id,
        email=cleaned_email,
        role=role,
        invited_by=invited_by,
        token=cleaned_token,
        expires_at=aware_expires_at,
    )
    db.add(invite)
    await db.commit()
    await db.refresh(invite)
    return invite


async def get_invite_by_token(db: AsyncSession, token: str) -> WorkspaceInvite | None:
    """Fetch a workspace invitation by token, short-circuiting blank tokens."""
    cleaned_token = token.strip()
    if not cleaned_token:
        return None
    result = await db.execute(
        select(WorkspaceInvite).where(WorkspaceInvite.token == cleaned_token)
    )
    return result.scalar_one_or_none()


async def get_invite_by_id(
    db: AsyncSession,
    invite_id: int,
    *,
    workspace_id: int | None = None,
) -> WorkspaceInvite | None:
    """Fetch a workspace invitation by ID, optionally scoped to a workspace."""
    stmt = select(WorkspaceInvite).where(WorkspaceInvite.id == invite_id)
    if workspace_id is not None:
        stmt = stmt.where(WorkspaceInvite.workspace_id == workspace_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_invites(
    db: AsyncSession,
    workspace_id: int,
    *,
    skip: int = 0,
    limit: int | None = None,
) -> list[WorkspaceInvite]:
    """List pending invitations for a workspace, newest first."""
    stmt = (
        select(WorkspaceInvite)
        .where(
            WorkspaceInvite.workspace_id == workspace_id,
            WorkspaceInvite.status == InviteStatus.PENDING,
        )
        .order_by(WorkspaceInvite.created_at.desc(), WorkspaceInvite.id.desc())
        .offset(max(0, skip))
    )
    if limit is not None:
        stmt = stmt.limit(max(1, min(limit, MAX_PAGE_LIMIT)))
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def update_invite_status(
    db: AsyncSession, invite: WorkspaceInvite, status: InviteStatus
) -> WorkspaceInvite:
    """Update the lifecycle status of a workspace invitation."""
    invite.status = status
    await db.commit()
    await db.refresh(invite)
    return invite


async def delete_invite(db: AsyncSession, invite: WorkspaceInvite) -> None:
    """Delete a workspace invitation."""
    await db.delete(invite)
    await db.commit()
