"""Application service backing the ``/agent`` conversation and ws-ticket endpoints.

Encapsulates workspace resolution, transaction commits, WebSocket ticket
issuance/redemption, and typed domain error mapping so that
``app.api.v1.endpoints.agent`` remains a thin HTTP adapter with zero direct
SQLAlchemy or repository usage.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Literal, cast

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import server_secret_matches
from app.repositories import (
    agent_repository,
    explanation_artifact_repository,
    workspace_repository,
)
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
from app.services.agent import tool_registry
from app.services.agent.conversation_service import (
    ConversationService,
    PlanConflictError,
)
from app.services.agent.tools.study_archive import (
    STUDY_ARCHIVE_TOOLS,
    execute_study_archive_tool,
)
from app.services.agent.ws_ticket import (
    TICKET_TTL_SECONDS,
    WsTicketError,
    issue_ws_ticket,
    redeem_ws_ticket,
)

logger = logging.getLogger(__name__)


class AgentEndpointError(Exception):
    """Base domain error raised by agent endpoint orchestration services."""


class WorkspaceNotFoundError(AgentEndpointError):
    """Raised when the authenticated user has no accessible workspace."""


class ConversationNotFoundError(AgentEndpointError):
    """Raised when a conversation does not exist or is not accessible."""


class AgentRunNotFoundError(AgentEndpointError):
    """Raised when an agent run does not exist or is not accessible."""


class AgentValidationError(AgentEndpointError):
    """Raised when an agent operation fails domain validation."""


class AgentPlanConflictError(AgentEndpointError):
    """Raised when a plan version/hash is stale or conflicts with current state."""


class AgentServiceUnavailableError(AgentEndpointError):
    """Raised when a backing agent execution or ticket service is unavailable."""


class AgentUnauthorizedError(AgentEndpointError):
    """Raised when server-secret or WebSocket ticket verification fails."""


class AgentToolNotFoundError(AgentEndpointError):
    """Raised when a requested agent tool is not registered."""


class AgentToolForbiddenError(AgentEndpointError):
    """Raised when a caller attempts direct execution of a non-read-only tool."""


class AgentEndpointService:
    """Coordinates workspace-scoped agent conversation, plan, and run workflows."""

    def __init__(
        self,
        db: AsyncSession,
        conversation_service: ConversationService | None = None,
    ) -> None:
        self._db = db
        self._conversations = (
            conversation_service
            if conversation_service is not None
            else ConversationService(db)
        )

    async def _resolve_workspace_id(self, user_id: int) -> int:
        """Return the user's own workspace or raise WorkspaceNotFoundError."""
        workspace_id = await workspace_repository.get_home_workspace_id(
            self._db, user_id
        )
        if workspace_id is None:
            raise WorkspaceNotFoundError("No workspace found for user")
        return workspace_id

    async def _conversation_workspace_id(
        self, conversation_id: int, user_id: int
    ) -> int:
        """Return the workspace an owned conversation was started in."""
        workspace_id = await agent_repository.get_conversation_workspace_id(
            self._db, conversation_id, user_id
        )
        if workspace_id is None:
            raise ConversationNotFoundError("Conversation not found")
        return workspace_id

    async def list_conversations(
        self,
        user_id: int,
        *,
        include_archived: bool = False,
    ) -> list[ConversationResponse]:
        """List the user's conversations from every workspace they belong to."""
        return await self._conversations.list_conversations(
            user_id,
            include_archived=include_archived,
        )

    async def create_conversation(
        self,
        user_id: int,
        payload: ConversationCreate | None = None,
    ) -> ConversationResponse:
        """Create a new conversation in the user's workspace and commit."""
        workspace_id = await self._resolve_workspace_id(user_id)
        result = await self._conversations.create_conversation(
            user_id, workspace_id, payload
        )
        await self._db.commit()
        return result

    async def get_conversation(
        self,
        conversation_id: int,
        user_id: int,
    ) -> ConversationResponse:
        """Fetch an owned conversation or raise ConversationNotFoundError."""
        workspace_id = await self._conversation_workspace_id(conversation_id, user_id)
        conv = await self._conversations.get_conversation(
            conversation_id, user_id, workspace_id
        )
        if conv is None:
            raise ConversationNotFoundError("Conversation not found")
        return conv

    async def update_conversation(
        self,
        conversation_id: int,
        user_id: int,
        payload: ConversationUpdate,
    ) -> ConversationResponse:
        """Update an owned conversation and commit, or raise ConversationNotFoundError."""
        workspace_id = await self._conversation_workspace_id(conversation_id, user_id)
        updated = await self._conversations.update_conversation(
            conversation_id, user_id, workspace_id, payload
        )
        if updated is None:
            raise ConversationNotFoundError("Conversation not found")
        await self._db.commit()
        return updated

    async def delete_conversation(
        self,
        conversation_id: int,
        user_id: int,
    ) -> None:
        """Delete an owned conversation and commit, or raise ConversationNotFoundError."""
        workspace_id = await self._conversation_workspace_id(conversation_id, user_id)
        deleted = await self._conversations.delete_conversation(
            conversation_id, user_id, workspace_id
        )
        if not deleted:
            raise ConversationNotFoundError("Conversation not found")
        await self._db.commit()

    async def get_conversation_history(
        self,
        conversation_id: int,
        user_id: int,
    ) -> ConversationHistoryResponse:
        """Load persisted message history for an owned conversation."""
        workspace_id = await self._conversation_workspace_id(conversation_id, user_id)
        history = await self._conversations.get_history(
            conversation_id, user_id, workspace_id
        )
        if history is None:
            raise ConversationNotFoundError("Conversation not found")
        return history

    async def send_message(
        self,
        conversation_id: int,
        user_id: int,
        payload: MessageCreate,
    ) -> dict[str, Any]:
        """Process a user message turn, commit, and serialize the response payload."""
        workspace_id = await self._conversation_workspace_id(conversation_id, user_id)
        try:
            turn = await self._conversations.send_message(
                conversation_id,
                payload.content,
                user_id,
                workspace_id,
            )
        except ValueError as exc:
            raise ConversationNotFoundError(str(exc)) from exc

        await self._db.commit()
        return {
            "messages": [m.model_dump() for m in turn.messages],
            "cards": [c.model_dump() for c in turn.cards],
            "questions": turn.questions,
            "plan": turn.plan.model_dump() if turn.plan else None,
        }

    async def create_plan(
        self,
        conversation_id: int,
        user_id: int,
    ) -> PlanResponse:
        """Create a versioned plan for an owned conversation and commit."""
        workspace_id = await self._conversation_workspace_id(conversation_id, user_id)
        try:
            result = await self._conversations.create_plan(
                conversation_id, user_id, workspace_id
            )
        except ValueError as exc:
            raise AgentValidationError(str(exc)) from exc

        await self._db.commit()
        return result

    async def approve_plan(
        self,
        conversation_id: int,
        plan_id: int,
        user_id: int,
        payload: PlanApproveRequest,
    ) -> PlanApprovalResponse:
        """Approve a reviewed plan version and enqueue its lead run."""
        workspace_id = await self._conversation_workspace_id(conversation_id, user_id)
        try:
            return await self._conversations.approve_plan(
                conversation_id,
                plan_id,
                user_id,
                workspace_id,
                plan_version=payload.plan_version,
                plan_hash=payload.plan_hash,
            )
        except PlanConflictError as exc:
            raise AgentPlanConflictError(str(exc)) from exc
        except ValueError as exc:
            raise AgentValidationError(str(exc)) from exc
        except RuntimeError as exc:
            logger.error(
                "Agent plan approval enqueue failed: conversation=%d plan=%d user=%d",
                conversation_id,
                plan_id,
                user_id,
            )
            raise AgentServiceUnavailableError(str(exc)) from exc

    async def cancel_run(
        self,
        conversation_id: int,
        run_id: int,
        user_id: int,
    ) -> RunCancelResponse:
        """Request idempotent cancellation of an owned conversation run."""
        workspace_id = await self._conversation_workspace_id(conversation_id, user_id)
        try:
            return await self._conversations.cancel_run(
                conversation_id, run_id, user_id, workspace_id
            )
        except LookupError as exc:
            raise AgentRunNotFoundError(str(exc)) from exc

    def list_registered_tools(self) -> list[AgentToolDefinitionResponse]:
        """Return all allowlisted tool definitions sorted by tool name."""
        definitions = tool_registry.snapshot_definitions()
        return [
            AgentToolDefinitionResponse(
                name=defn.name,
                description=defn.description,
                authorization=cast(
                    Literal["user_action", "auto_read", "auto_write"],
                    defn.authorization,
                ),
                profiles=sorted(defn.profiles),
                input_schema=defn.input_schema,
            )
            for _, defn in sorted(definitions.items(), key=lambda item: item[0])
        ]

    async def execute_read_only_tool(
        self,
        tool_name: str,
        user_id: int,
        payload: AgentToolExecuteRequest | None = None,
    ) -> AgentToolExecuteResponse:
        """Execute an allowlisted ``auto_read`` tool with tenant/workspace scoping."""
        defn = tool_registry.get_tool_definition(tool_name)
        if defn is None:
            raise AgentToolNotFoundError(f"Unknown agent tool: {tool_name}")
        if defn.authorization != "auto_read":
            raise AgentToolForbiddenError(
                f"Tool '{tool_name}' has authorization '{defn.authorization}' "
                "and cannot be executed without plan approval"
            )

        raw_arguments = payload.arguments if payload is not None else {}
        try:
            validated_args = tool_registry.validate_tool_arguments(
                tool_name, raw_arguments
            )
        except (ValueError, TypeError) as exc:
            raise AgentValidationError(str(exc)) from exc

        workspace_id = await self._resolve_workspace_id(user_id)
        started = time.monotonic()

        if tool_name in STUDY_ARCHIVE_TOOLS:
            try:
                result = await execute_study_archive_tool(
                    self._db,
                    tool_name=tool_name,
                    user_id=user_id,
                    workspace_id=workspace_id,
                    arguments=validated_args,
                )
            except (ValueError, TypeError) as exc:
                raise AgentValidationError(str(exc)) from exc
        elif tool_name == "get_explanation_artifact":
            artifact_id = validated_args.get("artifact_id")
            if (
                isinstance(artifact_id, bool)
                or not isinstance(artifact_id, int)
                or artifact_id < 1
            ):
                raise AgentValidationError("artifact_id must be a positive integer")
            artifact = await explanation_artifact_repository.get_artifact(
                self._db, artifact_id, user_id, workspace_id=workspace_id
            )
            raw_status = (
                getattr(artifact.status, "value", artifact.status) if artifact else None
            )
            result = {
                "artifact_id": artifact_id,
                "found": artifact is not None,
                "status": str(raw_status) if raw_status is not None else None,
            }
        else:
            raise AgentValidationError(
                f"Tool '{tool_name}' is not supported for direct read-only execution"
            )

        duration_s = round(max(0.0, time.monotonic() - started), 4)
        return AgentToolExecuteResponse(
            tool_name=tool_name,
            authorization="auto_read",
            result=result,
            duration_s=duration_s,
        )


class AgentWsTicketService:
    """Coordinates Redis-backed single-use WebSocket ticket issuance and redemption."""

    async def issue_ticket(
        self,
        *,
        user_id: int,
        email: str,
    ) -> WsTicketResponse:
        """Issue a single-use, 60-second WebSocket ticket for ezc-server."""
        try:
            ticket = await issue_ws_ticket(user_id=user_id, email=email)
        except WsTicketError as exc:
            logger.warning(
                "WebSocket ticket issuance failed: user=%d code=%s",
                user_id,
                exc.code,
            )
            raise AgentServiceUnavailableError(str(exc)) from exc
        return WsTicketResponse(ticket=ticket, expires_in=TICKET_TTL_SECONDS)

    async def redeem_ticket(
        self,
        ticket: str,
        *,
        server_secret: str | None,
    ) -> WsTicketRedeemResponse:
        """Verify shared server secret and atomically redeem a WebSocket ticket."""
        if not server_secret_matches(server_secret):
            raise AgentUnauthorizedError("Invalid server secret")
        try:
            redeemed = await redeem_ws_ticket(ticket)
        except WsTicketError as exc:
            raise AgentUnauthorizedError(str(exc)) from exc
        return WsTicketRedeemResponse(
            user_id=redeemed.user_id,
            email=redeemed.email,
            access_token=redeemed.access_token,
        )


def get_agent_endpoint_service(
    db: AsyncSession = Depends(get_db),
) -> AgentEndpointService:
    """FastAPI dependency provider for AgentEndpointService."""
    return AgentEndpointService(db)


def get_agent_ws_ticket_service() -> AgentWsTicketService:
    """FastAPI dependency provider for AgentWsTicketService (no DB session)."""
    return AgentWsTicketService()
