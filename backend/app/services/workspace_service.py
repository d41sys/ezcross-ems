import re
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import InviteStatus, WorkspaceRole
from app.models.workspace import Workspace, WorkspaceInvite, WorkspaceMember
from app.repositories import workspace_repository
from app.schemas.workspace import (
    WorkspaceCreate,
    WorkspaceInviteCreate,
    WorkspaceUpdate,
)

# Role hierarchy: OWNER > ADMIN > MEMBER > VIEWER
_ROLE_RANK: dict[WorkspaceRole, int] = {
    WorkspaceRole.OWNER: 4,
    WorkspaceRole.ADMIN: 3,
    WorkspaceRole.MEMBER: 2,
    WorkspaceRole.VIEWER: 1,
}


def _slugify(name: str) -> str:
    """Convert a name to a URL-safe slug."""
    slug = name.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "-", slug)
    slug = slug.strip("-")
    return slug[:200] if slug else "workspace"


async def generate_slug(db: AsyncSession, name: str) -> str:
    """Generate a unique slug from the workspace name."""
    base = _slugify(name)
    candidate = base
    existing = await workspace_repository.get_by_slug(db, candidate)
    if existing is None:
        return candidate
    # Append random suffix on collision
    for _ in range(5):
        suffix = secrets.token_hex(3)
        candidate = f"{base}-{suffix}"
        existing = await workspace_repository.get_by_slug(db, candidate)
        if existing is None:
            return candidate
    # Fallback: use a timestamp-based suffix
    return f"{base}-{secrets.token_hex(4)}"


async def create_workspace(
    db: AsyncSession, user_id: int, data: WorkspaceCreate
) -> Workspace:
    slug = data.slug if data.slug else await generate_slug(db, data.name)
    # Ensure slug is unique if caller provided one
    if data.slug:
        existing = await workspace_repository.get_by_slug(db, slug)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Slug '{slug}' is already taken",
            )
    return await workspace_repository.create(
        db, name=data.name, slug=slug, description=data.description, owner_id=user_id
    )


async def get_workspace_or_404(
    db: AsyncSession, workspace_id: int, user_id: int
) -> Workspace:
    workspace = await workspace_repository.get_by_id(db, workspace_id)
    if workspace is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )
    member = await workspace_repository.get_member(db, workspace_id, user_id)
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this workspace",
        )
    return workspace


def check_permission(member: WorkspaceMember, required_role: WorkspaceRole) -> None:
    """Raise 403 if the member's role is insufficient."""
    if _ROLE_RANK.get(member.role, 0) < _ROLE_RANK.get(required_role, 0):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires {required_role.value} role or higher",
        )


async def ensure_owner_can_be_changed(
    db: AsyncSession,
    workspace_id: int,
    acting_member: WorkspaceMember,
    target_member: WorkspaceMember,
) -> None:
    """Protect owner changes while allowing multi-owner management."""
    if target_member.role != WorkspaceRole.OWNER:
        return
    check_permission(acting_member, WorkspaceRole.OWNER)
    owner_count = await workspace_repository.count_members_by_role(
        db, workspace_id, WorkspaceRole.OWNER
    )
    if owner_count <= 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot remove or demote the last OWNER of a workspace",
        )


async def update_workspace(
    db: AsyncSession, workspace: Workspace, data: WorkspaceUpdate
) -> Workspace:
    return await workspace_repository.update(
        db, workspace, name=data.name, description=data.description
    )


async def invite_member(
    db: AsyncSession,
    workspace: Workspace,
    invited_by_user_id: int,
    data: WorkspaceInviteCreate,
    inviter_name: str = "A team member",
) -> WorkspaceInvite:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(days=7)
    invite = await workspace_repository.create_invite(
        db,
        workspace_id=workspace.id,
        email=data.email,
        role=data.role,
        invited_by=invited_by_user_id,
        token=token,
        expires_at=expires_at,
    )
    try:
        from app.services.email_service import send_invite_email  # noqa: PLC0415

        send_invite_email(
            invitee_email=data.email,
            inviter_name=inviter_name,
            workspace_name=workspace.name,
            invite_token=token,
        )
    except Exception as exc:  # noqa: BLE001
        import logging  # noqa: PLC0415

        logging.getLogger(__name__).warning(
            "Failed to send invite email to %s: %s", data.email, exc
        )
    return invite


async def accept_invite(
    db: AsyncSession, token: str, user_id: int, user_email: str
) -> WorkspaceMember:
    invite = await workspace_repository.get_invite_by_token(db, token)
    if invite is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found"
        )
    if invite.email.strip().lower() != user_email.strip().lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invite was issued for a different email address",
        )
    if invite.status != InviteStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invite is no longer valid",
        )
    now = datetime.now(UTC)
    if invite.expires_at.replace(tzinfo=UTC) < now:
        await workspace_repository.update_invite_status(
            db, invite, InviteStatus.EXPIRED
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invite has expired"
        )
    if invite.email.lower() != user_email.lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invite was issued for a different email address",
        )
    if invite.role == WorkspaceRole.OWNER:
        # Invites outlive the send-time check: the inviter must still be an
        # OWNER when an OWNER invite is accepted.
        inviter = await workspace_repository.get_member(
            db, invite.workspace_id, invite.invited_by
        )
        if inviter is None or inviter.role != WorkspaceRole.OWNER:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only workspace owners can grant the OWNER role",
            )
    # Check not already a member
    existing = await workspace_repository.get_member(db, invite.workspace_id, user_id)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already a member of this workspace",
        )
    member = await workspace_repository.add_member(
        db, invite.workspace_id, user_id, invite.role
    )
    await workspace_repository.update_invite_status(db, invite, InviteStatus.ACCEPTED)
    return member


async def create_personal_workspace(
    db: AsyncSession, user_id: int, user_name: str
) -> Workspace:
    """Create a personal workspace for a newly registered user."""
    slug = f"{user_id}-personal"
    # Check if slug already exists (shouldn't, but be safe)
    existing = await workspace_repository.get_by_slug(db, slug)
    if existing is not None:
        slug = f"{user_id}-personal-{secrets.token_hex(3)}"
    return await workspace_repository.create(
        db,
        name=f"{user_name}'s Workspace",
        slug=slug,
        description=None,
        owner_id=user_id,
    )
