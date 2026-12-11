"""Application service for workspace, member, and invite endpoints."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import WorkspaceRole
from app.models.workspace import Workspace, WorkspaceMember
from app.repositories import workspace_repository
from app.repositories.user import get_user_by_id
from app.schemas.workspace import (
    WorkspaceCreate,
    WorkspaceInviteCreate,
    WorkspaceInviteRead,
    WorkspaceMemberRead,
    WorkspaceMemberUpdate,
    WorkspaceRead,
    WorkspaceUpdate,
)
from app.services import workspace_service
from app.services.email_service import send_invite_email

logger = logging.getLogger(__name__)


class WorkspaceEndpointError(Exception):
    """Base domain error raised by workspace endpoint operations."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class WorkspaceMembershipError(WorkspaceEndpointError):
    """Raised when the acting user lacks workspace membership."""

    status_code = 403


class WorkspaceResourceNotFoundError(WorkspaceEndpointError):
    """Raised when a target member or invite does not exist in the workspace."""

    status_code = 404


def _build_workspace_read(
    workspace: Workspace,
    *,
    member_count: int | None = None,
) -> WorkspaceRead:
    return WorkspaceRead(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        description=workspace.description,
        owner_id=workspace.owner_id,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
        member_count=member_count,
    )


async def _build_member_read(
    db: AsyncSession,
    member: WorkspaceMember,
) -> WorkspaceMemberRead:
    user = await get_user_by_id(db, member.user_id)
    return WorkspaceMemberRead(
        id=member.id,
        workspace_id=member.workspace_id,
        user_id=member.user_id,
        role=member.role,
        joined_at=member.joined_at,
        user_email=user.email if user else None,
        user_name=user.name if user else None,
    )


async def _require_workspace_role(
    db: AsyncSession,
    *,
    workspace_id: int,
    user_id: int,
    required_role: WorkspaceRole,
) -> tuple[Workspace, WorkspaceMember]:
    workspace = await workspace_service.get_workspace_or_404(db, workspace_id, user_id)
    member = await workspace_repository.get_member(db, workspace_id, user_id)
    if member is None:
        raise WorkspaceMembershipError("You are not a member of this workspace")
    workspace_service.check_permission(member, required_role)
    return workspace, member


async def create_workspace(
    db: AsyncSession,
    *,
    user_id: int,
    payload: WorkspaceCreate,
) -> WorkspaceRead:
    workspace = await workspace_service.create_workspace(db, user_id, payload)
    members = await workspace_repository.list_members(db, workspace.id)
    return _build_workspace_read(workspace, member_count=len(members))


async def list_workspaces(
    db: AsyncSession,
    *,
    user_id: int,
) -> list[WorkspaceRead]:
    workspaces = await workspace_repository.list_for_user(db, user_id)
    return [WorkspaceRead.model_validate(w) for w in workspaces]


async def get_workspace(
    db: AsyncSession,
    *,
    workspace_id: int,
    user_id: int,
) -> WorkspaceRead:
    workspace = await workspace_service.get_workspace_or_404(db, workspace_id, user_id)
    members = await workspace_repository.list_members(db, workspace.id)
    return _build_workspace_read(workspace, member_count=len(members))


async def update_workspace(
    db: AsyncSession,
    *,
    workspace_id: int,
    user_id: int,
    payload: WorkspaceUpdate,
) -> WorkspaceRead:
    workspace, _ = await _require_workspace_role(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        required_role=WorkspaceRole.ADMIN,
    )
    updated = await workspace_service.update_workspace(db, workspace, payload)
    return WorkspaceRead.model_validate(updated)


async def delete_workspace(
    db: AsyncSession,
    *,
    workspace_id: int,
    user_id: int,
) -> None:
    workspace, _ = await _require_workspace_role(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        required_role=WorkspaceRole.OWNER,
    )
    await workspace_repository.delete(db, workspace)


async def list_members(
    db: AsyncSession,
    *,
    workspace_id: int,
    user_id: int,
) -> list[WorkspaceMemberRead]:
    await workspace_service.get_workspace_or_404(db, workspace_id, user_id)
    members = await workspace_repository.list_members(db, workspace_id)
    return [await _build_member_read(db, m) for m in members]


async def update_member_role(
    db: AsyncSession,
    *,
    workspace_id: int,
    acting_user_id: int,
    target_user_id: int,
    payload: WorkspaceMemberUpdate,
) -> WorkspaceMemberRead:
    _, acting_member = await _require_workspace_role(
        db,
        workspace_id=workspace_id,
        user_id=acting_user_id,
        required_role=WorkspaceRole.ADMIN,
    )
    target_member = await workspace_repository.get_member(
        db, workspace_id, target_user_id
    )
    if target_member is None:
        raise WorkspaceResourceNotFoundError("Member not found")
    if (
        payload.role == WorkspaceRole.OWNER
        and acting_member.role != WorkspaceRole.OWNER
    ):
        raise WorkspaceMembershipError("Only workspace owners can grant the OWNER role")

    is_owner_demotion = (
        target_member.role == WorkspaceRole.OWNER
        and payload.role != WorkspaceRole.OWNER
    )
    if is_owner_demotion:
        await workspace_service.ensure_owner_can_be_changed(
            db, workspace_id, acting_member, target_member
        )

    updated = await workspace_repository.update_member_role(
        db, target_member, payload.role
    )
    return await _build_member_read(db, updated)


async def remove_member(
    db: AsyncSession,
    *,
    workspace_id: int,
    acting_user_id: int,
    target_user_id: int,
) -> None:
    _, acting_member = await _require_workspace_role(
        db,
        workspace_id=workspace_id,
        user_id=acting_user_id,
        required_role=WorkspaceRole.ADMIN,
    )
    target_member = await workspace_repository.get_member(
        db, workspace_id, target_user_id
    )
    if target_member is None:
        raise WorkspaceResourceNotFoundError("Member not found")

    if target_member.role == WorkspaceRole.OWNER:
        await workspace_service.ensure_owner_can_be_changed(
            db, workspace_id, acting_member, target_member
        )
    await workspace_repository.remove_member(db, target_member)


async def send_invite(
    db: AsyncSession,
    *,
    workspace_id: int,
    user_id: int,
    inviter_name: str,
    payload: WorkspaceInviteCreate,
) -> WorkspaceInviteRead:
    workspace, acting_member = await _require_workspace_role(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        required_role=WorkspaceRole.ADMIN,
    )
    if (
        payload.role == WorkspaceRole.OWNER
        and acting_member.role != WorkspaceRole.OWNER
    ):
        raise WorkspaceMembershipError("Only workspace owners can grant the OWNER role")
    invite = await workspace_service.invite_member(
        db,
        workspace,
        user_id,
        payload,
        inviter_name=inviter_name,
    )
    return WorkspaceInviteRead.model_validate(invite)


async def list_invites(
    db: AsyncSession,
    *,
    workspace_id: int,
    user_id: int,
) -> list[WorkspaceInviteRead]:
    await _require_workspace_role(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        required_role=WorkspaceRole.ADMIN,
    )
    invites = await workspace_repository.list_invites(db, workspace_id)
    return [WorkspaceInviteRead.model_validate(i) for i in invites]


async def revoke_invite(
    db: AsyncSession,
    *,
    workspace_id: int,
    invite_id: int,
    user_id: int,
) -> None:
    await _require_workspace_role(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        required_role=WorkspaceRole.ADMIN,
    )
    invite = await workspace_repository.get_invite_by_id(db, invite_id)
    if invite is None or invite.workspace_id != workspace_id:
        raise WorkspaceResourceNotFoundError("Invite not found")
    await workspace_repository.delete_invite(db, invite)


async def resend_invite(
    db: AsyncSession,
    *,
    workspace_id: int,
    invite_id: int,
    user_id: int,
    inviter_name: str,
) -> WorkspaceInviteRead:
    workspace, _ = await _require_workspace_role(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        required_role=WorkspaceRole.ADMIN,
    )
    invite = await workspace_repository.get_invite_by_id(db, invite_id)
    if invite is None or invite.workspace_id != workspace_id:
        raise WorkspaceResourceNotFoundError("Invite not found")

    try:
        send_invite_email(
            invitee_email=invite.email,
            inviter_name=inviter_name,
            workspace_name=workspace.name,
            invite_token=invite.token,
        )
    except (RuntimeError, ValueError) as exc:
        # send_invite_email wraps SMTP/socket failures in RuntimeError and
        # rejects bad SMTP config or invite data with ValueError; the invite
        # itself stays valid, so log and return it like invite creation does.
        logger.warning(
            "Failed to resend invite email to %s for workspace %s: %s",
            invite.email,
            workspace_id,
            exc,
        )
    return WorkspaceInviteRead.model_validate(invite)


async def accept_invite(
    db: AsyncSession,
    *,
    token: str,
    user_id: int,
    user_email: str,
    user_name: str | None,
) -> WorkspaceMemberRead:
    member = await workspace_service.accept_invite(db, token, user_id, user_email)
    return WorkspaceMemberRead(
        id=member.id,
        workspace_id=member.workspace_id,
        user_id=member.user_id,
        role=member.role,
        joined_at=member.joined_at,
        user_email=user_email,
        user_name=user_name,
    )
