from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.enums import WorkspaceRole
from app.models.user import User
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

router = APIRouter(tags=["workspaces"])


# ── Workspace CRUD ──────────────────────────────────────────────────────────────


@router.post(
    "/workspaces",
    response_model=WorkspaceRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_workspace(
    payload: WorkspaceCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceRead:
    workspace = await workspace_service.create_workspace(db, current_user.id, payload)
    members = await workspace_repository.list_members(db, workspace.id)
    return WorkspaceRead.model_validate(
        {**workspace.__dict__, "member_count": len(members)}
    )


@router.get("/workspaces", response_model=list[WorkspaceRead])
async def list_workspaces(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[WorkspaceRead]:
    workspaces = await workspace_repository.list_for_user(db, current_user.id)
    return [WorkspaceRead.model_validate(w) for w in workspaces]


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def get_workspace(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceRead:
    workspace = await workspace_service.get_workspace_or_404(
        db, workspace_id, current_user.id
    )
    members = await workspace_repository.list_members(db, workspace.id)
    return WorkspaceRead.model_validate(
        {**workspace.__dict__, "member_count": len(members)}
    )


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def update_workspace(
    workspace_id: int,
    payload: WorkspaceUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceRead:
    workspace = await workspace_service.get_workspace_or_404(
        db, workspace_id, current_user.id
    )
    member = await workspace_repository.get_member(db, workspace_id, current_user.id)
    assert member is not None  # already validated by get_workspace_or_404
    workspace_service.check_permission(member, WorkspaceRole.ADMIN)
    updated = await workspace_service.update_workspace(db, workspace, payload)
    return WorkspaceRead.model_validate(updated)


@router.delete("/workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workspace(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    workspace = await workspace_service.get_workspace_or_404(
        db, workspace_id, current_user.id
    )
    member = await workspace_repository.get_member(db, workspace_id, current_user.id)
    assert member is not None
    workspace_service.check_permission(member, WorkspaceRole.OWNER)
    await workspace_repository.delete(db, workspace)


# ── Members ─────────────────────────────────────────────────────────────────────


@router.get(
    "/workspaces/{workspace_id}/members",
    response_model=list[WorkspaceMemberRead],
)
async def list_members(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[WorkspaceMemberRead]:
    await workspace_service.get_workspace_or_404(db, workspace_id, current_user.id)
    members = await workspace_repository.list_members(db, workspace_id)
    result: list[WorkspaceMemberRead] = []
    for m in members:
        user = await get_user_by_id(db, m.user_id)
        result.append(
            WorkspaceMemberRead(
                id=m.id,
                workspace_id=m.workspace_id,
                user_id=m.user_id,
                role=m.role,
                joined_at=m.joined_at,
                user_email=user.email if user else None,
                user_name=user.name if user else None,
            )
        )
    return result


@router.patch(
    "/workspaces/{workspace_id}/members/{user_id}",
    response_model=WorkspaceMemberRead,
)
async def update_member_role(
    workspace_id: int,
    user_id: int,
    payload: WorkspaceMemberUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceMemberRead:
    await workspace_service.get_workspace_or_404(db, workspace_id, current_user.id)
    acting_member = await workspace_repository.get_member(
        db, workspace_id, current_user.id
    )
    assert acting_member is not None
    workspace_service.check_permission(acting_member, WorkspaceRole.ADMIN)

    target_member = await workspace_repository.get_member(db, workspace_id, user_id)
    if target_member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Member not found"
        )
    if (
        payload.role == WorkspaceRole.OWNER
        and acting_member.role != WorkspaceRole.OWNER
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only workspace owners can grant the OWNER role",
        )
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
    user = await get_user_by_id(db, updated.user_id)
    return WorkspaceMemberRead(
        id=updated.id,
        workspace_id=updated.workspace_id,
        user_id=updated.user_id,
        role=updated.role,
        joined_at=updated.joined_at,
        user_email=user.email if user else None,
        user_name=user.name if user else None,
    )


@router.delete(
    "/workspaces/{workspace_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_member(
    workspace_id: int,
    user_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    await workspace_service.get_workspace_or_404(db, workspace_id, current_user.id)
    acting_member = await workspace_repository.get_member(
        db, workspace_id, current_user.id
    )
    assert acting_member is not None
    workspace_service.check_permission(acting_member, WorkspaceRole.ADMIN)

    target_member = await workspace_repository.get_member(db, workspace_id, user_id)
    if target_member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Member not found"
        )
    if target_member.role == WorkspaceRole.OWNER:
        await workspace_service.ensure_owner_can_be_changed(
            db, workspace_id, acting_member, target_member
        )
    await workspace_repository.remove_member(db, target_member)


# ── Invites ──────────────────────────────────────────────────────────────────────


@router.post(
    "/workspaces/{workspace_id}/invites",
    response_model=WorkspaceInviteRead,
    status_code=status.HTTP_201_CREATED,
)
async def send_invite(
    workspace_id: int,
    payload: WorkspaceInviteCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceInviteRead:
    workspace = await workspace_service.get_workspace_or_404(
        db, workspace_id, current_user.id
    )
    member = await workspace_repository.get_member(db, workspace_id, current_user.id)
    assert member is not None
    workspace_service.check_permission(member, WorkspaceRole.ADMIN)
    invite = await workspace_service.invite_member(
        db,
        workspace,
        current_user.id,
        payload,
        inviter_name=current_user.name or current_user.email,
    )
    return WorkspaceInviteRead.model_validate(invite)


@router.get(
    "/workspaces/{workspace_id}/invites",
    response_model=list[WorkspaceInviteRead],
)
async def list_invites(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[WorkspaceInviteRead]:
    await workspace_service.get_workspace_or_404(db, workspace_id, current_user.id)
    member = await workspace_repository.get_member(db, workspace_id, current_user.id)
    assert member is not None
    workspace_service.check_permission(member, WorkspaceRole.ADMIN)
    invites = await workspace_repository.list_invites(db, workspace_id)
    return [WorkspaceInviteRead.model_validate(i) for i in invites]


@router.delete(
    "/workspaces/{workspace_id}/invites/{invite_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def revoke_invite(
    workspace_id: int,
    invite_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    await workspace_service.get_workspace_or_404(db, workspace_id, current_user.id)
    member = await workspace_repository.get_member(db, workspace_id, current_user.id)
    assert member is not None
    workspace_service.check_permission(member, WorkspaceRole.ADMIN)
    invite = await workspace_repository.get_invite_by_id(db, invite_id)
    if invite is None or invite.workspace_id != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found"
        )
    await workspace_repository.delete_invite(db, invite)


@router.post(
    "/workspaces/{workspace_id}/invites/{invite_id}/resend",
    response_model=WorkspaceInviteRead,
)
async def resend_invite(
    workspace_id: int,
    invite_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceInviteRead:
    """Resend the invite email for a pending invite."""
    workspace = await workspace_service.get_workspace_or_404(
        db, workspace_id, current_user.id
    )
    member = await workspace_repository.get_member(db, workspace_id, current_user.id)
    assert member is not None
    workspace_service.check_permission(member, WorkspaceRole.ADMIN)
    invite = await workspace_repository.get_invite_by_id(db, invite_id)
    if invite is None or invite.workspace_id != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found"
        )
    try:
        from app.services.email_service import send_invite_email  # noqa: PLC0415

        send_invite_email(
            invitee_email=invite.email,
            inviter_name=current_user.name or current_user.email,
            workspace_name=workspace.name,
            invite_token=invite.token,
        )
    except Exception as exc:  # noqa: BLE001
        import logging  # noqa: PLC0415

        logging.getLogger(__name__).warning(
            "Failed to resend invite email to %s: %s", invite.email, exc
        )
    return WorkspaceInviteRead.model_validate(invite)


@router.post("/invites/{token}/accept", response_model=WorkspaceMemberRead)
async def accept_invite(
    token: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceMemberRead:
    member = await workspace_service.accept_invite(
        db, token, current_user.id, current_user.email
    )
    return WorkspaceMemberRead(
        id=member.id,
        workspace_id=member.workspace_id,
        user_id=member.user_id,
        role=member.role,
        joined_at=member.joined_at,
        user_email=current_user.email,
        user_name=current_user.name,
    )
