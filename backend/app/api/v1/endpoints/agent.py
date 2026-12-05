"""Agent conversation and planning API endpoints.

Thin handlers — business logic lives in ConversationService.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.security import server_secret_matches
from app.models.user import User
from app.repositories import workspace_repository
from app.schemas.agent import (
    ConversationCreate,
    ConversationHistoryResponse,
    ConversationResponse,
    ConversationUpdate,
    MessageCreate,
    PlanApprovalResponse,
    PlanApproveRequest,
    PlanResponse,
    RunCancelResponse,
    WsTicketRedeemResponse,
    WsTicketResponse,
)
from app.services.agent.conversation_service import (
    ConversationService,
    PlanConflictError,
)
from app.services.agent.ws_ticket import (
    TICKET_TTL_SECONDS,
    WsTicketError,
    issue_ws_ticket,
    redeem_ws_ticket,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agent", tags=["agent"])


async def _resolve_workspace_id(db: AsyncSession, user_id: int) -> int:
    """Return the user's first workspace or raise 404."""
    workspaces = await workspace_repository.list_for_user(db, user_id)
    if not workspaces:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No workspace found for user",
        )
    return workspaces[0].id


@router.get(
    "/conversations",
    response_model=list[ConversationResponse],
)
async def list_conversations_endpoint(
    include_archived: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ConversationResponse]:
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    return await svc.list_conversations(
        current_user.id,
        workspace_id,
        include_archived=include_archived,
    )


@router.post(
    "/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation_endpoint(
    payload: ConversationCreate | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ConversationResponse:
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    result = await svc.create_conversation(current_user.id, workspace_id, payload)
    await db.commit()
    return result


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationResponse,
)
async def get_conversation_endpoint(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ConversationResponse:
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    conv = await svc.get_conversation(conversation_id, current_user.id, workspace_id)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found"
        )
    return conv


@router.patch(
    "/conversations/{conversation_id}",
    response_model=ConversationResponse,
)
async def update_conversation_endpoint(
    conversation_id: int,
    payload: ConversationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ConversationResponse:
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    updated = await svc.update_conversation(
        conversation_id, current_user.id, workspace_id, payload
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found"
        )
    await db.commit()
    return updated


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_conversation_endpoint(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    deleted = await svc.delete_conversation(
        conversation_id, current_user.id, workspace_id
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found"
        )
    await db.commit()


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=ConversationHistoryResponse,
)
async def get_conversation_history_endpoint(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ConversationHistoryResponse:
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    history = await svc.get_history(conversation_id, current_user.id, workspace_id)
    if history is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found"
        )
    return history


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=dict,
    status_code=status.HTTP_201_CREATED,
)
async def send_message_endpoint(
    conversation_id: int,
    payload: MessageCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    try:
        turn = await svc.send_message(
            conversation_id,
            payload.content,
            current_user.id,
            workspace_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

    await db.commit()
    return {
        "messages": [m.model_dump() for m in turn.messages],
        "cards": [c.model_dump() for c in turn.cards],
        "questions": turn.questions,
        "plan": turn.plan.model_dump() if turn.plan else None,
    }


@router.post(
    "/conversations/{conversation_id}/plans",
    response_model=PlanResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_plan_endpoint(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PlanResponse:
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    try:
        result = await svc.create_plan(conversation_id, current_user.id, workspace_id)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
    await db.commit()
    return result


@router.post(
    "/conversations/{conversation_id}/plans/{plan_id}/approve",
    response_model=PlanApprovalResponse,
)
async def approve_plan_endpoint(
    conversation_id: int,
    plan_id: int,
    payload: PlanApproveRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PlanApprovalResponse:
    """Approve the reviewed plan version and start its run (idempotent)."""
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    try:
        return await svc.approve_plan(
            conversation_id,
            plan_id,
            current_user.id,
            workspace_id,
            plan_version=payload.plan_version,
            plan_hash=payload.plan_hash,
        )
    except PlanConflictError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(e),
        )


@router.post(
    "/conversations/{conversation_id}/runs/{run_id}/cancel",
    response_model=RunCancelResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def cancel_run_endpoint(
    conversation_id: int,
    run_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RunCancelResponse:
    """Request cancellation of an agent run (idempotent).

    A queued run is revoked and returned as ``cancelled``. A running run gets
    ``cancellation_requested_at`` and stops at the worker's next checkpoint
    (before any further tool call or child experiment enqueue). A finished run
    is returned unchanged.

    Child experiments the run enqueued that are still queued are revoked and
    cancelled. Children already running finish; ``run.running_children``
    reports how many.
    """
    workspace_id = await _resolve_workspace_id(db, current_user.id)
    svc = ConversationService(db)
    try:
        return await svc.cancel_run(
            conversation_id, run_id, current_user.id, workspace_id
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post(
    "/ws-ticket",
    response_model=WsTicketResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_ws_ticket_endpoint(
    current_user: User = Depends(get_current_user),
) -> WsTicketResponse:
    """Issue a single-use, 60s ticket the browser redeems via ezc-server hello."""
    ticket = await issue_ws_ticket(user_id=current_user.id, email=current_user.email)
    return WsTicketResponse(ticket=ticket, expires_in=TICKET_TTL_SECONDS)


@router.post(
    "/ws-ticket/{ticket}/redeem",
    response_model=WsTicketRedeemResponse,
)
async def redeem_ws_ticket_endpoint(
    ticket: str,
    x_ezc_server_secret: str | None = Header(default=None, alias="X-EZC-Server-Secret"),
) -> WsTicketRedeemResponse:
    """Redeem a ticket for ezc-server. Protected by the shared server secret."""
    if not server_secret_matches(x_ezc_server_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid server secret",
        )
    try:
        redeemed = await redeem_ws_ticket(ticket)
    except WsTicketError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    return WsTicketRedeemResponse(
        user_id=redeemed.user_id,
        email=redeemed.email,
        access_token=redeemed.access_token,
    )
