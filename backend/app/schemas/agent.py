"""Pydantic v2 schemas for the agent domain."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _ensure_finite_nested(value: Any) -> Any:
    """Iteratively reject NaN/±Inf anywhere inside nested payloads."""
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError("Non-finite float values (NaN, Inf) are not allowed")
        elif isinstance(current, dict):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current.keys())
            stack.extend(current.values())
        elif isinstance(current, (list, tuple, set, frozenset)):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current)
    return value


def _ensure_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Value must not be blank")
    return value


# ── Experiment intent and input cards ─────────────────────────────────────────

InputStatus = Literal["proposed", "confirmed", "invalid", "unavailable"]


class ExperimentIntent(BaseModel):
    """Raw user message describing what they want to do."""

    model_config = ConfigDict(allow_inf_nan=False)

    text: str = Field(min_length=1, max_length=4000)

    @field_validator("text")
    @classmethod
    def _text_not_blank(cls, v: str) -> str:
        return _ensure_non_blank(v)


class InputCard(BaseModel):
    """A single confirmed/proposed/invalid/unavailable input value."""

    model_config = ConfigDict(allow_inf_nan=False)

    field: str = Field(min_length=1, max_length=128)
    value: Any
    status: InputStatus = "proposed"
    label: str = ""
    error: str | None = None

    @field_validator("field")
    @classmethod
    def _field_not_blank(cls, v: str) -> str:
        return _ensure_non_blank(v)

    @field_validator("value")
    @classmethod
    def _value_finite(cls, v: Any) -> Any:
        return _ensure_finite_nested(v)


class InputExtractionResult(BaseModel):
    """Result of extracting structured inputs from a user message."""

    model_config = ConfigDict(allow_inf_nan=False)

    cards: list[InputCard] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    plan_ready: bool = False


class AgentContextInput(BaseModel):
    """Authorized context references supplied with a conversation message."""

    model_config = ConfigDict(allow_inf_nan=False)

    workspace_id: int | None = Field(default=None, ge=1)
    environment_id: int | None = Field(default=None, ge=1)
    experiment_id: int | None = Field(default=None, ge=1)
    explanation_artifact_id: int | None = Field(default=None, ge=1)


# ── Plan ──────────────────────────────────────────────────────────────────────


class PlanPayload(BaseModel):
    """Typed plan body — the immutable payload stored alongside the hash."""

    model_config = ConfigDict(allow_inf_nan=False)

    objective: str = ""
    expected_result: str = ""
    environment_changes: dict[str, Any] | None = None
    environment_draft: dict[str, Any] | None = None
    dataset_id: int | None = Field(default=None, ge=1)
    column_mappings: dict[str, str] | None = None
    service: Literal["forecasting", "optimisation"] = "forecasting"
    algorithm_ids: list[str] = Field(default_factory=list)
    kpi_ids: list[str] = Field(default_factory=list)
    horizon_days: int = Field(default=60, ge=1, le=3650)
    constraints: dict[str, Any] | None = None
    baseline: str | None = None
    specialist_tasks: list[str] = Field(default_factory=list)
    explanation_methods: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    estimated_runtime_s: float | None = Field(default=None, ge=0.0)

    @field_validator("environment_changes", "environment_draft", "constraints")
    @classmethod
    def _nested_dicts_finite(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        _ensure_finite_nested(v)
        return v


class PlanCreateRequest(BaseModel):
    """Request to generate a plan from confirmed inputs."""

    model_config = ConfigDict(allow_inf_nan=False)

    inputs: list[InputCard] = Field(default_factory=list)


class PlanResponse(BaseModel):
    """Returned to the frontend for plan review."""

    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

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

    @field_validator("payload")
    @classmethod
    def _payload_finite(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_nested(v)
        return v


# ── Run ───────────────────────────────────────────────────────────────────────


class PlanApproveRequest(BaseModel):
    """Approve-and-run: the exact plan version and hash the user reviewed."""

    model_config = ConfigDict(allow_inf_nan=False)

    plan_version: int = Field(ge=1)
    plan_hash: str = Field(min_length=1, max_length=128)

    @field_validator("plan_hash")
    @classmethod
    def _plan_hash_not_blank(cls, v: str) -> str:
        return _ensure_non_blank(v)


class RunResponse(BaseModel):
    """Returned after a run is created or reused."""

    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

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

    model_config = ConfigDict(allow_inf_nan=False)

    run: RunResponse
    conversation: ConversationResponse


class PlanApprovalResponse(BaseModel):
    """Approved plan, the run it started (reused when approved again) and
    the conversation it moved to running."""

    model_config = ConfigDict(allow_inf_nan=False)

    plan: PlanResponse
    run: RunResponse
    conversation: ConversationResponse


# ── Conversation ──────────────────────────────────────────────────────────────


class ConversationCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    title: str = Field(default="New conversation", min_length=1, max_length=255)

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, v: str) -> str:
        return _ensure_non_blank(v)


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    archived: bool | None = None
    title: str | None = Field(default=None, min_length=1, max_length=255)

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, v: str | None) -> str | None:
        return None if v is None else _ensure_non_blank(v)


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    workspace_id: int
    owner_id: int
    title: str
    state: str
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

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

    @field_validator("entity_refs", "citations")
    @classmethod
    def _refs_finite(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        _ensure_finite_nested(v)
        return v


class ConversationHistoryResponse(BaseModel):
    """Stored state of a conversation: messages, input cards, current plan."""

    model_config = ConfigDict(allow_inf_nan=False)

    messages: list[MessageResponse]
    cards: list[InputCard]
    plan: PlanResponse | None = None
    # Latest run of the conversation, so a reload shows its current state.
    run: RunResponse | None = None


class MessageCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    content: str = Field(min_length=1, max_length=8000)

    @field_validator("content")
    @classmethod
    def _content_not_blank(cls, v: str) -> str:
        return _ensure_non_blank(v)


# ── ezc-server WebSocket tickets ──────────────────────────────────────────────


class WsTicketResponse(BaseModel):
    """Opaque single-use ticket the browser passes to ezc-server on hello."""

    model_config = ConfigDict(allow_inf_nan=False)

    ticket: str
    expires_in: int = Field(default=60, ge=1)


class WsTicketRedeemResponse(BaseModel):
    """Identity returned to ezc-server after redeeming a ticket."""

    model_config = ConfigDict(allow_inf_nan=False)

    user_id: int
    email: str
    access_token: str


# ── Session audit copy (ezc harness) ─────────────────────────────────────────

MAX_AUDIT_BATCH = 100
MAX_AUDIT_ENTRY_BYTES = 512 * 1024
_AUDIT_KINDS = ("message", "model_change", "custom")


class SessionEntryIn(BaseModel):
    """One harness log entry at its 1-based position in the session log."""

    model_config = ConfigDict(allow_inf_nan=False)

    seq: int = Field(ge=1)
    entry: dict[str, Any]

    @field_validator("entry")
    @classmethod
    def _entry_finite(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_nested(v)
        return v

    def _parse_entry_ts(self) -> datetime:
        ts = datetime.fromisoformat(self.entry["timestamp"])
        return ts if ts.tzinfo else ts.replace(tzinfo=UTC)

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
            self._parse_entry_ts()
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("entry.timestamp must be an ISO-8601 string") from exc
        size = len(
            json.dumps(entry, ensure_ascii=False, allow_nan=False).encode("utf-8")
        )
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
        return self._parse_entry_ts()


class AppendEntriesRequest(BaseModel):
    """Batch of entries to append. The session start is derived from the first entry."""

    model_config = ConfigDict(allow_inf_nan=False)

    entries: list[SessionEntryIn] = Field(min_length=1, max_length=MAX_AUDIT_BATCH)

    @model_validator(mode="after")
    def _unique_seq(self) -> AppendEntriesRequest:
        seqs = [e.seq for e in self.entries]
        if len(set(seqs)) != len(seqs):
            raise ValueError("entries must have distinct seq values")
        return self


class AppendEntriesResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    accepted: int
    duplicates: int
    divergent: list[int]
    last_seq: int


class SessionEntryOut(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    seq: int
    kind: str
    custom_type: str | None
    entry_ts: datetime
    origin: str
    entry: dict[str, Any]

    @field_validator("entry")
    @classmethod
    def _entry_finite(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_nested(v)
        return v


class SessionOutcomeOut(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    seq: int
    entry_ts: datetime
    data: Any = None

    @field_validator("data")
    @classmethod
    def _data_finite(cls, v: Any) -> Any:
        return _ensure_finite_nested(v)


class SessionSummary(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    session_id: str
    started_at: datetime
    entry_count: int
    last_seq: int
    last_entry_at: datetime
    last_outcome: SessionOutcomeOut | None


# ── Allowlisted tool inspection & read-only execution ─────────────────────────


class AgentToolDefinitionResponse(BaseModel):
    """Metadata and JSON Schema for one allowlisted agent tool."""

    model_config = ConfigDict(allow_inf_nan=False)

    name: str
    description: str
    authorization: Literal["user_action", "auto_read", "auto_write"]
    profiles: list[str]
    input_schema: dict[str, Any]

    @field_validator("input_schema")
    @classmethod
    def _schema_finite(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_nested(v)
        return v


class AgentToolExecuteRequest(BaseModel):
    """Arguments payload for executing an allowlisted ``auto_read`` tool."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    arguments: dict[str, Any] = Field(default_factory=dict)

    @field_validator("arguments")
    @classmethod
    def _arguments_finite(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_nested(v)
        return v


class AgentToolExecuteResponse(BaseModel):
    """Structured result envelope returned by a read-only agent tool call."""

    model_config = ConfigDict(allow_inf_nan=False)

    tool_name: str
    authorization: Literal["auto_read"]
    result: dict[str, Any]
    duration_s: float = Field(ge=0.0)

    @field_validator("result")
    @classmethod
    def _result_finite(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_nested(v)
        return v
