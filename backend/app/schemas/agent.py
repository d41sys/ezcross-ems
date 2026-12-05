"""Pydantic v2 schemas for the agent domain."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# ── Experiment intent and input cards ─────────────────────────────────────────

InputStatus = Literal["proposed", "confirmed", "invalid", "unavailable"]


class ExperimentIntent(BaseModel):
    """Raw user message describing what they want to do."""

    text: str = Field(min_length=1, max_length=4000)


class InputCard(BaseModel):
    """A single confirmed/proposed/invalid/unavailable input value."""

    field: str = Field(min_length=1, max_length=128)
    value: Any
    status: InputStatus = "proposed"
    label: str = ""
    error: str | None = None


class InputExtractionResult(BaseModel):
    """Result of extracting structured inputs from a user message."""

    cards: list[InputCard] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    plan_ready: bool = False


class AgentContextInput(BaseModel):
    """Authorized context references supplied with a conversation message."""

    workspace_id: int | None = None
    environment_id: int | None = None
    experiment_id: int | None = None
    explanation_artifact_id: int | None = None


# ── Plan ──────────────────────────────────────────────────────────────────────


class PlanPayload(BaseModel):
    """Typed plan body — the immutable payload stored alongside the hash."""

    objective: str = ""
    expected_result: str = ""
    environment_changes: dict[str, Any] | None = None
    environment_draft: dict[str, Any] | None = None
    dataset_id: int | None = None
    column_mappings: dict[str, str] | None = None
    service: Literal["forecasting", "optimisation"] = "forecasting"
    algorithm_ids: list[str] = Field(default_factory=list)
    kpi_ids: list[str] = Field(default_factory=list)
    horizon_days: int = 60
    constraints: dict[str, Any] | None = None
    baseline: str | None = None
    specialist_tasks: list[str] = Field(default_factory=list)
    explanation_methods: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    estimated_runtime_s: float | None = None


class PlanCreateRequest(BaseModel):
    """Request to generate a plan from confirmed inputs."""

    inputs: list[InputCard] = Field(default_factory=list)


class PlanResponse(BaseModel):
    """Returned to the frontend for plan review."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    conversation_id: int
    version: int
    content_hash: str
    payload: dict[str, Any]
    state: str
    approved_by: int | None = None
    approved_at: datetime | None = None
    created_at: datetime
    diff: str | None = None
    diff_additions: int | None = None
    diff_deletions: int | None = None


# ── Run ───────────────────────────────────────────────────────────────────────


class PlanApproveRequest(BaseModel):
    """Approve-and-run: the exact plan version and hash the user reviewed."""

    plan_version: int = Field(ge=1)
    plan_hash: str = Field(min_length=1, max_length=128)


class RunResponse(BaseModel):
    """Returned after a run is created or reused."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    plan_id: int
    status: str
    idempotency_key: str
    cancellation_requested_at: datetime | None = None
    finished_at: datetime | None = None
    # Child experiments already running when cancel was requested; they finish.
    running_children: int = 0
    created_at: datetime


class RunCancelResponse(BaseModel):
    """Run and its conversation after a cancellation request."""

    run: RunResponse
    conversation: ConversationResponse


class PlanApprovalResponse(BaseModel):
    """Approved plan, the run it started (reused when approved again) and
    the conversation it moved to running."""

    plan: PlanResponse
    run: RunResponse
    conversation: ConversationResponse


# ── Conversation ──────────────────────────────────────────────────────────────


class ConversationCreate(BaseModel):
    title: str = Field(default="New conversation", max_length=255)


class ConversationUpdate(BaseModel):
    archived: bool | None = None
    title: str | None = Field(default=None, min_length=1, max_length=255)


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int
    owner_id: int
    title: str
    state: str
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    conversation_id: int
    role: str
    message_type: str
    content: str
    entity_refs: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    reasoning_summary: str | None = None
    reasoning_duration_s: float | None = None
    created_at: datetime


class ConversationHistoryResponse(BaseModel):
    """Stored state of a conversation: messages, input cards, current plan."""

    messages: list[MessageResponse]
    cards: list[InputCard]
    plan: PlanResponse | None = None
    # Latest run of the conversation, so a reload shows its current state.
    run: RunResponse | None = None


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


# ── ezc-server WebSocket tickets ──────────────────────────────────────────────


class WsTicketResponse(BaseModel):
    """Opaque single-use ticket the browser passes to ezc-server on hello."""

    ticket: str
    expires_in: int = 60


class WsTicketRedeemResponse(BaseModel):
    """Identity returned to ezc-server after redeeming a ticket."""

    user_id: int
    email: str
    access_token: str


# ── Session audit copy (ezc harness) ─────────────────────────────────────────

MAX_AUDIT_BATCH = 100
MAX_AUDIT_ENTRY_BYTES = 512 * 1024
_AUDIT_KINDS = ("message", "model_change", "custom")


class SessionEntryIn(BaseModel):
    """One harness log entry at its 1-based position in the session log."""

    seq: int = Field(ge=1)
    entry: dict[str, Any]

    @model_validator(mode="after")
    def _check_entry(self) -> SessionEntryIn:
        entry = self.entry
        if entry.get("type") not in _AUDIT_KINDS:
            raise ValueError(f"entry.type must be one of {', '.join(_AUDIT_KINDS)}")
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not 0 < len(entry_id) <= 192:
            raise ValueError("entry.id must be a string of 1-192 characters")
        parent = entry.get("parentId")
        if parent is not None and (not isinstance(parent, str) or len(parent) > 192):
            raise ValueError("entry.parentId must be null or a string of <=192 chars")
        if entry["type"] == "custom":
            custom_type = entry.get("customType")
            if not isinstance(custom_type, str) or not 0 < len(custom_type) <= 64:
                raise ValueError("entry.customType must be a string of 1-64 chars")
        try:
            self.entry_ts  # noqa: B018  (property validates the timestamp)
        except (TypeError, ValueError) as exc:
            raise ValueError("entry.timestamp must be an ISO-8601 string") from exc
        size = len(json.dumps(entry, ensure_ascii=False).encode("utf-8"))
        if size > MAX_AUDIT_ENTRY_BYTES:
            raise ValueError(
                f"entry is {size} bytes; the limit is {MAX_AUDIT_ENTRY_BYTES}"
            )
        return self

    @property
    def entry_id(self) -> str:
        return str(self.entry["id"])

    @property
    def parent_id(self) -> str | None:
        parent = self.entry.get("parentId")
        return None if parent is None else str(parent)

    @property
    def kind(self) -> str:
        return str(self.entry["type"])

    @property
    def custom_type(self) -> str | None:
        return str(self.entry["customType"]) if self.kind == "custom" else None

    @property
    def entry_ts(self) -> datetime:
        ts = datetime.fromisoformat(self.entry["timestamp"])
        return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


class AppendEntriesRequest(BaseModel):
    """Batch of entries to append. The session start is derived from the first entry."""

    entries: list[SessionEntryIn] = Field(min_length=1, max_length=MAX_AUDIT_BATCH)

    @model_validator(mode="after")
    def _unique_seq(self) -> AppendEntriesRequest:
        seqs = [e.seq for e in self.entries]
        if len(set(seqs)) != len(seqs):
            raise ValueError("entries must have distinct seq values")
        return self


class AppendEntriesResponse(BaseModel):
    accepted: int
    duplicates: int
    divergent: list[int]
    last_seq: int


class SessionEntryOut(BaseModel):
    seq: int
    kind: str
    custom_type: str | None
    entry_ts: datetime
    origin: str
    entry: dict[str, Any]


class SessionOutcomeOut(BaseModel):
    seq: int
    entry_ts: datetime
    data: Any = None


class SessionSummary(BaseModel):
    session_id: str
    started_at: datetime
    entry_count: int
    last_seq: int
    last_entry_at: datetime
    last_outcome: SessionOutcomeOut | None
