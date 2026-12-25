"""Agent conversation and planning API endpoints.

Thin HTTP adapter — workspace resolution, transaction commits, WebSocket
tickets, and conversation orchestration live in ``AgentEndpointService`` and
``AgentWsTicketService``.
"""

from __future__ import annotations

from typing import Any, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.core.deps import get_current_user, get_session_user
from app.models.user import User
from app.schemas.agent import (
    AgentToolDefinitionResponse,
    AgentToolExecuteRequest,
    AgentToolExecuteResponse,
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
from app.services.agent_endpoint_service import (
    AgentEndpointError,
    AgentEndpointService,
    AgentPlanConflictError,
    AgentRunNotFoundError,
    AgentServiceUnavailableError,
    AgentToolForbiddenError,
    AgentToolNotFoundError,
    AgentUnauthorizedError,
    AgentValidationError,
    AgentWsTicketService,
    ConversationNotFoundError,
    WorkspaceNotFoundError,
    get_agent_endpoint_service,
    get_agent_ws_ticket_service,
)

router = APIRouter(prefix="/agent", tags=["agent"])


def _raise_http_error(exc: AgentEndpointError) -> NoReturn:
    """Translate typed agent domain exceptions into FastAPI HTTPExceptions."""
    if isinstance(
        exc,
        (
            WorkspaceNotFoundError,
            ConversationNotFoundError,
            AgentRunNotFoundError,
            AgentToolNotFoundError,
        ),
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(exc, AgentToolForbiddenError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    if isinstance(exc, AgentPlanConflictError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    if isinstance(exc, AgentValidationError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    if isinstance(exc, AgentServiceUnavailableError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    if isinstance(exc, AgentUnauthorizedError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Agent request failed",
    ) from exc


@router.get(
    "/tools",
    response_model=list[AgentToolDefinitionResponse],
)
async def list_agent_tools_endpoint(
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> list[AgentToolDefinitionResponse]:
    """List all allowlisted agent tools with their schemas and authorization levels."""
    del current_user
    return service.list_registered_tools()


@router.post(
    "/tools/{tool_name}/execute",
    response_model=AgentToolExecuteResponse,
)
async def execute_agent_read_tool_endpoint(
    tool_name: str,
    payload: AgentToolExecuteRequest | None = None,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> AgentToolExecuteResponse:
    """Execute an allowlisted ``auto_read`` tool scoped to the authenticated user."""
    try:
        return await service.execute_read_only_tool(
            tool_name,
            current_user.id,
            payload,
        )
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.get(
    "/conversations",
    response_model=list[ConversationResponse],
)
async def list_conversations_endpoint(
    include_archived: bool = False,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> list[ConversationResponse]:
    try:
        return await service.list_conversations(
            current_user.id,
            include_archived=include_archived,
        )
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.post(
    "/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation_endpoint(
    payload: ConversationCreate | None = None,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> ConversationResponse:
    try:
        return await service.create_conversation(current_user.id, payload)
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationResponse,
)
async def get_conversation_endpoint(
    conversation_id: int,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> ConversationResponse:
    try:
        return await service.get_conversation(conversation_id, current_user.id)
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.patch(
    "/conversations/{conversation_id}",
    response_model=ConversationResponse,
)
async def update_conversation_endpoint(
    conversation_id: int,
    payload: ConversationUpdate,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> ConversationResponse:
    try:
        return await service.update_conversation(
            conversation_id, current_user.id, payload
        )
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_conversation_endpoint(
    conversation_id: int,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> None:
    try:
        await service.delete_conversation(conversation_id, current_user.id)
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=ConversationHistoryResponse,
)
async def get_conversation_history_endpoint(
    conversation_id: int,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> ConversationHistoryResponse:
    try:
        return await service.get_conversation_history(conversation_id, current_user.id)
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=dict,
    status_code=status.HTTP_201_CREATED,
)
async def send_message_endpoint(
    conversation_id: int,
    payload: MessageCreate,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await service.send_message(conversation_id, current_user.id, payload)
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.post(
    "/conversations/{conversation_id}/plans",
    response_model=PlanResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_plan_endpoint(
    conversation_id: int,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> PlanResponse:
    try:
        return await service.create_plan(conversation_id, current_user.id)
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.post(
    "/conversations/{conversation_id}/plans/{plan_id}/approve",
    response_model=PlanApprovalResponse,
)
async def approve_plan_endpoint(
    conversation_id: int,
    plan_id: int,
    payload: PlanApproveRequest,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> PlanApprovalResponse:
    """Approve the reviewed plan version and start its run (idempotent)."""
    try:
        return await service.approve_plan(
            conversation_id, plan_id, current_user.id, payload
        )
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.post(
    "/conversations/{conversation_id}/runs/{run_id}/cancel",
    response_model=RunCancelResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def cancel_run_endpoint(
    conversation_id: int,
    run_id: int,
    service: AgentEndpointService = Depends(get_agent_endpoint_service),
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
    try:
        return await service.cancel_run(conversation_id, run_id, current_user.id)
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.post(
    "/ws-ticket",
    response_model=WsTicketResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_ws_ticket_endpoint(
    ws_service: AgentWsTicketService = Depends(get_agent_ws_ticket_service),
    current_user: User = Depends(get_session_user),
) -> WsTicketResponse:
    """Issue a single-use, 60s ticket the browser redeems via ezc-server hello."""
    try:
        return await ws_service.issue_ticket(
            user_id=current_user.id,
            email=current_user.email,
        )
    except AgentEndpointError as exc:
        _raise_http_error(exc)


@router.post(
    "/ws-ticket/{ticket}/redeem",
    response_model=WsTicketRedeemResponse,
)
async def redeem_ws_ticket_endpoint(
    ticket: str,
    x_ezc_server_secret: str | None = Header(default=None, alias="X-EZC-Server-Secret"),
    ws_service: AgentWsTicketService = Depends(get_agent_ws_ticket_service),
) -> WsTicketRedeemResponse:
    """Redeem a ticket for ezc-server. Protected by the shared server secret."""
    try:
        return await ws_service.redeem_ticket(
            ticket,
            server_secret=x_ezc_server_secret,
        )
    except AgentEndpointError as exc:
        _raise_http_error(exc)
