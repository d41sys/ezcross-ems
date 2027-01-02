"""Conversation lifecycle service.

Coordinates messages, inputs, plans, and gateway interactions for a single
agent conversation. Endpoint handlers call this; they never contain business
logic.
"""

from __future__ import annotations

import copy
import difflib
import hmac
import importlib
import json
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import AgentInput
from app.models.enums import AgentConversationState, AgentPlanState, AgentRunState
from app.repositories.agent_repository import (
    append_message,
    create_conversation,
    create_plan,
    create_run,
    get_conversation,
    get_current_plan,
    get_latest_run,
    get_plan_by_id,
    get_run,
    get_run_by_idempotency,
    list_conversations,
    list_inputs,
    list_messages,
    upsert_input,
)
from app.repositories.agent_repository import (
    approve_plan as repo_approve_plan,
)
from app.repositories.agent_repository import (
    delete_conversation as repo_delete_conversation,
)
from app.repositories.agent_repository import (
    update_conversation as repo_update_conversation,
)
from app.schemas.agent import (
    ConversationCreate,
    ConversationHistoryResponse,
    ConversationResponse,
    ConversationUpdate,
    InputCard,
    InputStatus,
    MessageResponse,
    PlanApprovalResponse,
    PlanPayload,
    PlanResponse,
    RunCancelResponse,
    RunResponse,
)
from app.services.agent.context_service import ResolvedContext, resolve_context
from app.services.agent.contracts import GatewayEvent, ReasoningSummary
from app.services.agent.input_service import InputCollector
from app.services.agent.plan_service import hash_plan, validate_plan_inputs
from app.services.agent.run_cancellation import (
    count_running_children,
    request_run_cancellation,
)
from app.services.agent.state import assert_plan_transition
from app.tasks.agent_task import run_lead_agent

logger = logging.getLogger(__name__)

DEFAULT_CONVERSATION_TITLE: Final[str] = "New conversation"
MAX_TITLE_LENGTH: Final[int] = 255
MAX_CONVERSATION_LIST_LIMIT: Final[int] = 200
MAX_PLAN_HASH_LENGTH: Final[int] = 128


def _build_enqueue_errors() -> tuple[type[Exception], ...]:
    errors: list[type[Exception]] = [OSError, TimeoutError, RuntimeError, ValueError]
    for module_name, attr_name in (
        ("celery.exceptions", "CeleryError"),
        ("kombu.exceptions", "KombuError"),
        ("redis.exceptions", "RedisError"),
    ):
        try:
            mod = importlib.import_module(module_name)
        except ImportError:
            continue
        exc_cls = getattr(mod, attr_name, None)
        if isinstance(exc_cls, type) and issubclass(exc_cls, Exception):
            errors.append(exc_cls)
    return tuple(errors)


_ENQUEUE_ERRORS: Final[tuple[type[Exception], ...]] = _build_enqueue_errors()


def _require_positive_id(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _validate_lookup_id(value: int, field_name: str) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if value <= 0:
        return None
    return value


def _require_int_in_range(
    value: int, field_name: str, *, minimum: int, maximum: int
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if value < minimum or value > maximum:
        raise ValueError(f"{field_name} must be between {minimum} and {maximum}")
    return value


def _parse_input_status(raw: str) -> InputStatus:
    if raw == "proposed":
        return "proposed"
    if raw == "confirmed":
        return "confirmed"
    if raw == "invalid":
        return "invalid"
    if raw == "unavailable":
        return "unavailable"
    raise ValueError(f"Invalid input status: {raw!r}")


def _to_card(inp: AgentInput) -> InputCard:
    return InputCard(
        field=inp.field,
        value=copy.deepcopy(inp.value),
        status=_parse_input_status(inp.status),
    )


def _extract_reasoning(
    gateway_events: Sequence[GatewayEvent] | None,
) -> tuple[str | None, float | None]:
    if not gateway_events:
        return None, None
    for ev in gateway_events:
        if not isinstance(ev, ReasoningSummary):
            continue
        summary = ev.summary.strip() if isinstance(ev.summary, str) else ""
        if not summary:
            continue
        duration: float | None = None
        if (
            ev.duration_s is not None
            and not isinstance(ev.duration_s, bool)
            and isinstance(ev.duration_s, (int, float))
            and math.isfinite(ev.duration_s)
            and ev.duration_s >= 0.0
        ):
            duration = float(ev.duration_s)
        return summary, duration
    return None, None


class PlanConflictError(ValueError):
    """The reviewed plan version/hash is no longer the current plan."""


@dataclass(frozen=True)
class ConversationTurn:
    """Result of processing a user message through the conversation."""

    conversation: ConversationResponse
    messages: list[MessageResponse]
    cards: list[InputCard]
    plan: PlanResponse | None = None
    questions: list[str] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "messages", list(self.messages))
        object.__setattr__(self, "cards", [c.model_copy(deep=True) for c in self.cards])
        if self.questions is not None:
            object.__setattr__(self, "questions", list(self.questions))


class ConversationService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.collector = InputCollector()

    async def create_conversation(
        self,
        user_id: int,
        workspace_id: int,
        payload: ConversationCreate | None = None,
    ) -> ConversationResponse:
        _require_positive_id(user_id, "user_id")
        _require_positive_id(workspace_id, "workspace_id")
        raw_title = payload.title if payload else DEFAULT_CONVERSATION_TITLE
        title = raw_title.strip()[:MAX_TITLE_LENGTH] or DEFAULT_CONVERSATION_TITLE
        conv = await create_conversation(self.db, workspace_id, user_id, title)
        return ConversationResponse.model_validate(conv)

    async def get_conversation(
        self,
        conversation_id: int,
        user_id: int,
        workspace_id: int,
    ) -> ConversationResponse | None:
        _require_positive_id(user_id, "user_id")
        _require_positive_id(workspace_id, "workspace_id")
        checked_id = _validate_lookup_id(conversation_id, "conversation_id")
        if checked_id is None:
            return None
        conv = await get_conversation(self.db, checked_id, user_id, workspace_id)
        if conv is None:
            return None
        return ConversationResponse.model_validate(conv)

    async def list_conversations(
        self,
        user_id: int,
        workspace_id: int | None = None,
        limit: int = 50,
        include_archived: bool = False,
    ) -> list[ConversationResponse]:
        _require_positive_id(user_id, "user_id")
        if workspace_id is not None:
            _require_positive_id(workspace_id, "workspace_id")
        _require_int_in_range(
            limit, "limit", minimum=1, maximum=MAX_CONVERSATION_LIST_LIMIT
        )
        if not isinstance(include_archived, bool):
            raise TypeError("include_archived must be a boolean")
        convs = await list_conversations(
            self.db,
            user_id,
            workspace_id,
            limit=limit,
            include_archived=include_archived,
        )
        return [ConversationResponse.model_validate(c) for c in convs]

    async def update_conversation(
        self,
        conversation_id: int,
        user_id: int,
        workspace_id: int,
        payload: ConversationUpdate,
    ) -> ConversationResponse | None:
        _require_positive_id(user_id, "user_id")
        _require_positive_id(workspace_id, "workspace_id")
        checked_id = _validate_lookup_id(conversation_id, "conversation_id")
        if checked_id is None:
            return None
        clean_title: str | None = None
        if payload.title is not None:
            clean_title = payload.title.strip()
            if not clean_title:
                raise ValueError("Conversation title cannot be blank")
            clean_title = clean_title[:MAX_TITLE_LENGTH]

        conv = await get_conversation(self.db, checked_id, user_id, workspace_id)
        if conv is None or conv.owner_id != user_id:
            return None
        next_state: str | None = None
        if payload.archived is True:
            next_state = AgentConversationState.ARCHIVED
        elif (
            payload.archived is False and conv.state == AgentConversationState.ARCHIVED
        ):
            next_state = AgentConversationState.COLLECTING
        updated = await repo_update_conversation(
            self.db,
            conv,
            title=clean_title,
            state=next_state,
        )
        return ConversationResponse.model_validate(updated)

    async def delete_conversation(
        self,
        conversation_id: int,
        user_id: int,
        workspace_id: int,
    ) -> bool:
        _require_positive_id(user_id, "user_id")
        _require_positive_id(workspace_id, "workspace_id")
        checked_id = _validate_lookup_id(conversation_id, "conversation_id")
        if checked_id is None:
            return False
        conv = await get_conversation(self.db, checked_id, user_id, workspace_id)
        if conv is None or conv.owner_id != user_id:
            return False
        await repo_delete_conversation(self.db, conv)
        return True

    async def get_history(
        self,
        conversation_id: int,
        user_id: int,
        workspace_id: int,
    ) -> ConversationHistoryResponse | None:
        """Stored messages, input cards and current plan of one conversation."""
        _require_positive_id(user_id, "user_id")
        _require_positive_id(workspace_id, "workspace_id")
        checked_id = _validate_lookup_id(conversation_id, "conversation_id")
        if checked_id is None:
            return None
        conv = await get_conversation(self.db, checked_id, user_id, workspace_id)
        if conv is None:
            return None
        messages = await list_messages(self.db, checked_id)
        inputs = await list_inputs(self.db, checked_id)
        plan = await get_current_plan(self.db, checked_id)
        run = await get_latest_run(self.db, checked_id)
        return ConversationHistoryResponse(
            messages=[MessageResponse.model_validate(m) for m in messages],
            cards=[_to_card(inp) for inp in inputs],
            plan=PlanResponse.model_validate(plan) if plan else None,
            run=RunResponse.model_validate(run) if run else None,
        )

    async def send_message(
        self,
        conversation_id: int,
        content: str,
        user_id: int,
        workspace_id: int,
        context: ResolvedContext | None = None,
        gateway_events: list[GatewayEvent] | None = None,
    ) -> ConversationTurn:
        """Process a user message: store it, collect inputs, return updated state."""
        _require_positive_id(user_id, "user_id")
        _require_positive_id(workspace_id, "workspace_id")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Message content cannot be empty")
        checked_id = _validate_lookup_id(conversation_id, "conversation_id")
        if checked_id is None:
            raise ValueError("Conversation not found or access denied")

        if (
            context is not None
            and context.workspace_id is not None
            and context.workspace_id != workspace_id
        ):
            raise ValueError("Context workspace does not match conversation workspace")

        conv = await get_conversation(self.db, checked_id, user_id, workspace_id)
        if conv is None:
            raise ValueError("Conversation not found or access denied")
        if conv.state == AgentConversationState.ARCHIVED:
            raise ValueError("Cannot send messages to an archived conversation")

        # Store user message
        await append_message(self.db, checked_id, "user", content)

        # Resolve context if not provided
        if context is None:
            context = await resolve_context(self.db, user_id, workspace_id=workspace_id)

        # Load existing confirmed inputs
        existing_inputs = await list_inputs(self.db, checked_id)
        confirmed_cards = tuple(
            InputCard(
                field=inp.field,
                value=copy.deepcopy(inp.value),
                status="confirmed",
            )
            for inp in existing_inputs
            if inp.status == "confirmed"
        )

        # Collect new inputs
        result = await self.collector.collect(
            message=content,
            confirmed_cards=confirmed_cards,
            authorized_context=context,
            gateway_events=gateway_events,
        )

        # Persist confirmed cards
        for card in result.cards:
            if card.status == "confirmed":
                await upsert_input(
                    self.db,
                    checked_id,
                    card.field,
                    copy.deepcopy(card.value),
                    "confirmed",
                )

        # Build response
        all_inputs = await list_inputs(self.db, checked_id)
        all_cards = [_to_card(inp) for inp in all_inputs]

        # Extract real provider reasoning summary if present (never invent or hardcode)
        reasoning_summary, reasoning_duration_s = _extract_reasoning(gateway_events)

        # Generate assistant reply message if questions or inputs changed
        if result.questions:
            assistant_content = result.questions[0]
            await append_message(
                self.db,
                checked_id,
                "assistant",
                assistant_content,
                reasoning_summary=reasoning_summary,
                reasoning_duration_s=reasoning_duration_s,
            )
        elif result.plan_ready:
            await append_message(
                self.db,
                checked_id,
                "assistant",
                "All required inputs are confirmed. I've prepared an experiment plan for your review.",
                reasoning_summary=reasoning_summary,
                reasoning_duration_s=reasoning_duration_s,
            )
        else:
            await append_message(
                self.db,
                checked_id,
                "assistant",
                "I've updated the experiment inputs. What else would you like to configure?",
                reasoning_summary=reasoning_summary,
                reasoning_duration_s=reasoning_duration_s,
            )
        messages = await list_messages(self.db, checked_id, limit=50)
        msg_responses = [MessageResponse.model_validate(m) for m in messages]
        plan = await get_current_plan(self.db, checked_id)
        plan_resp = PlanResponse.model_validate(plan) if plan else None

        conv_resp = ConversationResponse.model_validate(conv)

        return ConversationTurn(
            conversation=conv_resp,
            messages=msg_responses,
            cards=all_cards,
            plan=plan_resp,
            questions=result.questions or None,
        )

    async def create_plan(
        self,
        conversation_id: int,
        user_id: int,
        workspace_id: int,
    ) -> PlanResponse:
        """Generate a plan from confirmed inputs. Fails if inputs are incomplete."""
        _require_positive_id(user_id, "user_id")
        _require_positive_id(workspace_id, "workspace_id")
        checked_id = _validate_lookup_id(conversation_id, "conversation_id")
        if checked_id is None:
            raise ValueError("Conversation not found or access denied")

        conv = await get_conversation(self.db, checked_id, user_id, workspace_id)
        if conv is None:
            raise ValueError("Conversation not found or access denied")
        if conv.state == AgentConversationState.ARCHIVED:
            raise ValueError("Cannot create a plan for an archived conversation")

        existing_inputs = await list_inputs(self.db, checked_id)
        cards = [_to_card(inp) for inp in existing_inputs]

        missing = validate_plan_inputs([c.model_dump() for c in cards])
        if missing:
            raise ValueError(
                f"Cannot create plan: missing required fields: {', '.join(missing)}"
            )

        # Build payload from confirmed inputs with defensive copies
        by_field = {c.field: c for c in cards if c.status == "confirmed"}
        payload = PlanPayload(
            service=by_field["service"].value,
            algorithm_ids=list(by_field["algorithm_ids"].value),
            kpi_ids=list(by_field["kpi_ids"].value),
        )

        current = await get_current_plan(self.db, checked_id)
        next_version = (current.version + 1) if current else 1

        plan = await create_plan(
            self.db,
            checked_id,
            version=next_version,
            content_hash=hash_plan(payload),
            payload=payload.model_dump(mode="json"),
        )

        plan_resp = PlanResponse.model_validate(plan)
        if current is not None and current.payload != plan.payload:
            old_str = json.dumps(
                current.payload, indent=2, sort_keys=True, allow_nan=False
            ).splitlines()
            new_str = json.dumps(
                plan.payload, indent=2, sort_keys=True, allow_nan=False
            ).splitlines()
            diff_lines = list(
                difflib.unified_diff(
                    old_str,
                    new_str,
                    fromfile=f"plan_v{current.version}.json",
                    tofile=f"plan_v{next_version}.json",
                    lineterm="",
                )
            )
            if diff_lines:
                plan_resp.diff = "\n".join(diff_lines)
                plan_resp.diff_additions = sum(
                    1
                    for line in diff_lines
                    if line.startswith("+") and not line.startswith("+++")
                )
                plan_resp.diff_deletions = sum(
                    1
                    for line in diff_lines
                    if line.startswith("-") and not line.startswith("---")
                )
        return plan_resp

    async def approve_plan(
        self,
        conversation_id: int,
        plan_id: int,
        user_id: int,
        workspace_id: int,
        plan_version: int,
        plan_hash: str,
    ) -> PlanApprovalResponse:
        """Approve the reviewed plan and start its lead run (atomic, idempotent).

        Approving an already-approved plan again returns the run it started;
        only a newly created run is enqueued. Commits before enqueueing so the
        worker can read the run.
        """
        _require_positive_id(user_id, "user_id")
        _require_positive_id(workspace_id, "workspace_id")
        _require_positive_id(plan_version, "plan_version")
        if (
            not isinstance(plan_hash, str)
            or not plan_hash.strip()
            or len(plan_hash) > MAX_PLAN_HASH_LENGTH
        ):
            raise ValueError("plan_hash must be a non-empty string")
        checked_conv_id = _validate_lookup_id(conversation_id, "conversation_id")
        if checked_conv_id is None:
            raise ValueError("Conversation not found or access denied")
        checked_plan_id = _validate_lookup_id(plan_id, "plan_id")
        if checked_plan_id is None:
            raise ValueError("Plan not found or access denied")

        conv = await get_conversation(self.db, checked_conv_id, user_id, workspace_id)
        if conv is None:
            raise ValueError("Conversation not found or access denied")
        if conv.state == AgentConversationState.ARCHIVED:
            raise ValueError("Cannot approve a plan for an archived conversation")

        plan = await get_plan_by_id(self.db, checked_plan_id, user_id, workspace_id)
        if plan is None or plan.conversation_id != checked_conv_id:
            raise ValueError("Plan not found or access denied")
        current = await get_current_plan(self.db, checked_conv_id)
        if (
            current is None
            or current.id != plan.id
            or plan.version != plan_version
            or not hmac.compare_digest(plan.content_hash, plan_hash)
        ):
            raise PlanConflictError(
                "Plan changed since review; reload and approve again"
            )

        assert_plan_transition(AgentPlanState(plan.state), AgentPlanState.APPROVED)
        if plan.state != AgentPlanState.APPROVED:
            plan = await repo_approve_plan(self.db, plan, user_id)

        idempotency_key = f"plan-{plan.id}-{plan.content_hash}"
        run = await get_run_by_idempotency(self.db, idempotency_key)
        created = run is None
        if run is None:
            try:
                run = await create_run(self.db, plan.id, idempotency_key)
                conv.state = AgentConversationState.RUNNING
                await self.db.commit()
            except IntegrityError:
                await self.db.rollback()
                existing_run = await get_run_by_idempotency(self.db, idempotency_key)
                if existing_run is None:
                    raise
                run = existing_run
                created = False
                refreshed_plan = await get_plan_by_id(
                    self.db, checked_plan_id, user_id, workspace_id
                )
                refreshed_conv = await get_conversation(
                    self.db, checked_conv_id, user_id, workspace_id
                )
                if refreshed_plan is not None:
                    plan = refreshed_plan
                if refreshed_conv is not None:
                    conv = refreshed_conv
        else:
            await self.db.commit()

        if created:
            try:
                task = run_lead_agent.delay(
                    run.id,
                    checked_conv_id,
                    copy.deepcopy(plan.payload),
                    user_id,
                    workspace_id,
                )
            except _ENQUEUE_ERRORS as exc:
                logger.error("Failed to enqueue agent run %d: %s", run.id, exc)
                run.status = AgentRunState.FAILED
                run.error_summary = "Could not start the run"
                conv.state = AgentConversationState.FAILED
                try:
                    await self.db.commit()
                except SQLAlchemyError:
                    logger.exception(
                        "Failed to persist failed state for agent run %d", run.id
                    )
                raise RuntimeError("Failed to enqueue agent run") from exc
            # Only this column is written, so a worker that already started
            # the run is not overwritten.
            raw_task_id = getattr(task, "id", None)
            run.celery_task_id = str(raw_task_id) if raw_task_id is not None else None
            await self.db.commit()

        await self.db.refresh(conv)
        return PlanApprovalResponse(
            plan=PlanResponse.model_validate(plan),
            run=RunResponse.model_validate(run),
            conversation=ConversationResponse.model_validate(conv),
        )

    async def cancel_run(
        self,
        conversation_id: int,
        run_id: int,
        user_id: int,
        workspace_id: int,
    ) -> RunCancelResponse:
        """Cancel a run of this conversation (idempotent).

        Queued runs are revoked and cancelled; running runs are flagged and
        stop at the worker's next checkpoint; terminal runs are unchanged.
        """
        _require_positive_id(user_id, "user_id")
        _require_positive_id(workspace_id, "workspace_id")
        checked_conv_id = _validate_lookup_id(conversation_id, "conversation_id")
        if checked_conv_id is None:
            raise LookupError("Conversation not found or access denied")
        checked_run_id = _validate_lookup_id(run_id, "run_id")
        if checked_run_id is None:
            raise LookupError("Run not found or access denied")

        conv = await get_conversation(self.db, checked_conv_id, user_id, workspace_id)
        if conv is None:
            raise LookupError("Conversation not found or access denied")
        run = await get_run(self.db, checked_run_id, user_id, workspace_id)
        if run is None:
            raise LookupError("Run not found or access denied")
        plan = await get_plan_by_id(self.db, run.plan_id, user_id, workspace_id)
        if plan is None or plan.conversation_id != checked_conv_id:
            raise LookupError("Run not found or access denied")
        run = await request_run_cancellation(self.db, run)
        response = RunResponse.model_validate(run)
        response.running_children = await count_running_children(self.db, run.id)
        await self.db.refresh(conv)
        return RunCancelResponse(
            run=response, conversation=ConversationResponse.model_validate(conv)
        )
