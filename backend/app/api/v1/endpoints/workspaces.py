"""Workspace, member, and invite HTTP endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.workspace import (
    WorkspaceCreate,
    WorkspaceInviteCreate,
    WorkspaceInviteRead,
    WorkspaceMemberRead,
    WorkspaceMemberUpdate,
    WorkspaceRead,
    WorkspaceUpdate,
)
from app.services import workspace_endpoint_service
from app.services.workspace_endpoint_service import WorkspaceEndpointError

router = APIRouter(tags=["workspaces"])


def _to_http_error(exc: WorkspaceEndpointError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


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
    try:
        return await workspace_endpoint_service.create_workspace(
            db, user_id=current_user.id, payload=payload
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


@router.get("/workspaces", response_model=list[WorkspaceRead])
async def list_workspaces(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[WorkspaceRead]:
    return await workspace_endpoint_service.list_workspaces(db, user_id=current_user.id)


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def get_workspace(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceRead:
    try:
        return await workspace_endpoint_service.get_workspace(
            db, workspace_id=workspace_id, user_id=current_user.id
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def update_workspace(
    workspace_id: int,
    payload: WorkspaceUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceRead:
    try:
        return await workspace_endpoint_service.update_workspace(
            db, workspace_id=workspace_id, user_id=current_user.id, payload=payload
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


@router.delete("/workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workspace(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    try:
        await workspace_endpoint_service.delete_workspace(
            db, workspace_id=workspace_id, user_id=current_user.id
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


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
    try:
        return await workspace_endpoint_service.list_members(
            db, workspace_id=workspace_id, user_id=current_user.id
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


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
    try:
        return await workspace_endpoint_service.update_member_role(
            db,
            workspace_id=workspace_id,
            acting_user_id=current_user.id,
            target_user_id=user_id,
            payload=payload,
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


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
    try:
        await workspace_endpoint_service.remove_member(
            db,
            workspace_id=workspace_id,
            acting_user_id=current_user.id,
            target_user_id=user_id,
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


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
    try:
        return await workspace_endpoint_service.send_invite(
            db,
            workspace_id=workspace_id,
            user_id=current_user.id,
            inviter_name=current_user.name or current_user.email,
            payload=payload,
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


@router.get(
    "/workspaces/{workspace_id}/invites",
    response_model=list[WorkspaceInviteRead],
)
async def list_invites(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[WorkspaceInviteRead]:
    try:
        return await workspace_endpoint_service.list_invites(
            db, workspace_id=workspace_id, user_id=current_user.id
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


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
    try:
        await workspace_endpoint_service.revoke_invite(
            db, workspace_id=workspace_id, invite_id=invite_id, user_id=current_user.id
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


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
    try:
        return await workspace_endpoint_service.resend_invite(
            db,
            workspace_id=workspace_id,
            invite_id=invite_id,
            user_id=current_user.id,
            inviter_name=current_user.name or current_user.email,
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc


@router.post("/invites/{token}/accept", response_model=WorkspaceMemberRead)
async def accept_invite(
    token: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceMemberRead:
    try:
        return await workspace_endpoint_service.accept_invite(
            db,
            token=token,
            user_id=current_user.id,
            user_email=current_user.email,
            user_name=current_user.name,
        )
    except WorkspaceEndpointError as exc:
        raise _to_http_error(exc) from exc
