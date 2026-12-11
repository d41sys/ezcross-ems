"""
Audit logging service for EU AI Act compliance.
Phase 0: Foundation for tracking all AI decisions, human overrides, and system actions.

Article 12 (Record-keeping):
- Automatically log all AI system outputs
- Enable demonstration of compliance
- Retention period as required by regulation

Article 14 (Human oversight):
- Log human override actions
- Track who, what, when, why for all interventions
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.explanation import AIDecision

MAX_AUDIT_LIMIT = 1000
MAX_SHORT_TEXT_LENGTH = 50
MAX_OVERRIDE_REASON_LENGTH = 4000
MAX_PAYLOAD_DEPTH = 12
MAX_PAYLOAD_STRING_LENGTH = 4000

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_BEARER_OR_BASIC_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{4,}\.eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b"
)
_CREDENTIAL_URI_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")

_SENSITIVE_KEY_MARKERS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "auth_header",
    "cookie",
    "private_key",
    "privatekey",
    "credential",
    "access_key",
    "accesskey",
    "session_id",
    "sessionid",
    "connection_string",
    "dsn",
    "jwt",
)


def _require_db(db: AsyncSession | None) -> AsyncSession:
    if db is None:
        raise ValueError("db session is required")
    return db


def _require_positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _require_non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def _is_sensitive_key(key: str) -> bool:
    normalized = re.sub(r"[-\s.]+", "_", key.strip().lower())
    return any(marker in normalized for marker in _SENSITIVE_KEY_MARKERS)


def _redact_inline_secrets(text: str) -> str:
    text = _BEARER_OR_BASIC_RE.sub(r"\1 [REDACTED]", text)
    text = _JWT_RE.sub("[REDACTED_JWT]", text)
    text = _CREDENTIAL_URI_RE.sub(r"\1[REDACTED]@", text)
    return text


def _sanitize_str(value: str, *, max_length: int = MAX_PAYLOAD_STRING_LENGTH) -> str:
    cleaned = _CONTROL_CHARS_RE.sub(" ", value).strip()
    cleaned = _redact_inline_secrets(cleaned)
    if len(cleaned) > max_length:
        return cleaned[:max_length]
    return cleaned


def _validate_short_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    cleaned = _sanitize_str(value, max_length=MAX_SHORT_TEXT_LENGTH + 1)
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string")
    if len(cleaned) > MAX_SHORT_TEXT_LENGTH:
        raise ValueError(
            f"{field_name} exceeds maximum length of {MAX_SHORT_TEXT_LENGTH}"
        )
    return cleaned


def _validate_filter_text(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    if _CONTROL_CHARS_RE.search(value):
        raise ValueError(f"{field_name} must not contain control characters")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_SHORT_TEXT_LENGTH:
        raise ValueError(
            f"{field_name} exceeds maximum length of {MAX_SHORT_TEXT_LENGTH}"
        )
    return cleaned


def _validate_override_reason(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("override_reason must be a string")
    cleaned = _CONTROL_CHARS_RE.sub(" ", value).strip()
    cleaned = _redact_inline_secrets(cleaned)
    if not cleaned:
        raise ValueError("override_reason must be a non-empty string")
    if len(cleaned) > MAX_OVERRIDE_REASON_LENGTH:
        raise ValueError(
            f"override_reason exceeds maximum length of {MAX_OVERRIDE_REASON_LENGTH}"
        )
    return cleaned


def _sanitize_value(value: Any, *, depth: int, seen: set[int]) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return 0.0 if value == 0.0 else value
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        as_float = float(value)
        if not math.isfinite(as_float):
            return None
        return 0.0 if as_float == 0.0 else as_float
    if isinstance(value, str):
        return _sanitize_str(value)
    if isinstance(value, (bytes, bytearray)):
        return "[BINARY_REDACTED]"
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return _sanitize_value(value.value, depth=depth, seen=seen)
    if isinstance(value, Mapping):
        if depth >= MAX_PAYLOAD_DEPTH:
            return "[TRUNCATED]"
        obj_id = id(value)
        if obj_id in seen:
            return "[CIRCULAR]"
        seen.add(obj_id)
        try:
            sanitized_dict: dict[str, Any] = {}
            for raw_k, raw_v in value.items():
                clean_k = _sanitize_str(str(raw_k), max_length=256)
                if _is_sensitive_key(clean_k):
                    sanitized_dict[clean_k] = "[REDACTED]"
                else:
                    sanitized_dict[clean_k] = _sanitize_value(
                        raw_v, depth=depth + 1, seen=seen
                    )
            return sanitized_dict
        finally:
            seen.remove(obj_id)
    if isinstance(value, (list, tuple, set, frozenset)):
        if depth >= MAX_PAYLOAD_DEPTH:
            return "[TRUNCATED]"
        obj_id = id(value)
        if obj_id in seen:
            return "[CIRCULAR]"
        seen.add(obj_id)
        try:
            return [_sanitize_value(item, depth=depth + 1, seen=seen) for item in value]
        finally:
            seen.remove(obj_id)
    return _sanitize_str(str(value))


def _sanitize_payload(payload: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError(f"{field_name} must be a mapping")
    sanitized = _sanitize_value(payload, depth=0, seen=set())
    assert isinstance(sanitized, dict)
    return sanitized


class AuditService:
    """
    Centralized audit logging for EU AI Act compliance.

    All AI decisions, recommendations, and human overrides flow through this service.
    Provides immutable audit trail for compliance demonstration.
    """

    @staticmethod
    async def log_ai_decision(
        db: AsyncSession,
        simulation_id: int,
        user_id: int,
        algorithm: str,
        decision_type: str,
        input_data: dict[str, Any],
        output_decision: dict[str, Any],
        shap_explanation_id: int | None = None,
    ) -> AIDecision:
        """
        Log an AI decision (optimization run, recommendation, etc.).

        Args:
            simulation_id: Related simulation/experiment
            user_id: User who triggered the decision
            algorithm: Algorithm name (SAC, PPO, MILP, etc.)
            decision_type: "optimization" | "recommendation" | "override"
            input_data: Scenario parameters, constraints
            output_decision: Results, recommendations, actions
            shap_explanation_id: Link to SHAP explanation if available

        Returns:
            Created AIDecision record
        """
        session = _require_db(db)
        validated_sim_id = _require_positive_int(simulation_id, "simulation_id")
        validated_user_id = _require_positive_int(user_id, "user_id")
        validated_algo = _validate_short_text(algorithm, "algorithm")
        validated_type = _validate_short_text(decision_type, "decision_type")
        validated_shap_id = (
            _require_positive_int(shap_explanation_id, "shap_explanation_id")
            if shap_explanation_id is not None
            else None
        )
        safe_input = _sanitize_payload(input_data, "input_data")
        safe_output = _sanitize_payload(output_decision, "output_decision")

        log_entry = AIDecision(
            simulation_id=validated_sim_id,
            user_id=validated_user_id,
            algorithm=validated_algo,
            decision_type=validated_type,
            input_data=safe_input,
            output_decision=safe_output,
            shap_explanation_id=validated_shap_id,
            human_override=False,
            decision_timestamp=datetime.now(UTC),
        )

        session.add(log_entry)
        try:
            await session.commit()
            await session.refresh(log_entry)
        except Exception:
            await session.rollback()
            raise

        return log_entry

    @staticmethod
    async def log_human_override(
        db: AsyncSession,
        decision_log_id: int,
        override_by_user_id: int,
        override_reason: str,
        *,
        expected_user_id: int | None = None,
    ) -> AIDecision:
        """
        Log a human override of an AI decision.

        EU AI Act Article 14: Human oversight must be traceable.

        Args:
            decision_log_id: Original AI decision being overridden
            override_by_user_id: User performing override
            override_reason: Free text justification
            expected_user_id: Optional tenant owner ID to scope override lookup

        Returns:
            Updated AIDecision record with override metadata
        """
        session = _require_db(db)
        validated_decision_id = _require_positive_int(
            decision_log_id, "decision_log_id"
        )
        validated_override_user_id = _require_positive_int(
            override_by_user_id, "override_by_user_id"
        )
        safe_reason = _validate_override_reason(override_reason)

        stmt = select(AIDecision).where(AIDecision.id == validated_decision_id)
        if expected_user_id is not None:
            validated_owner_id = _require_positive_int(
                expected_user_id, "expected_user_id"
            )
            stmt = stmt.where(AIDecision.user_id == validated_owner_id)

        result = await session.execute(stmt)
        log_entry = result.scalar_one_or_none()

        if not log_entry:
            raise ValueError(f"AIDecision {validated_decision_id} not found")

        if log_entry.human_override:
            raise ValueError(
                f"AIDecision {validated_decision_id} has already been overridden"
            )

        log_entry.human_override = True
        log_entry.override_by_user_id = validated_override_user_id
        log_entry.override_reason = safe_reason
        log_entry.override_timestamp = datetime.now(UTC)

        try:
            await session.commit()
            await session.refresh(log_entry)
        except Exception:
            await session.rollback()
            raise

        return log_entry

    @staticmethod
    async def get_audit_trail(
        db: AsyncSession,
        simulation_id: int | None = None,
        user_id: int | None = None,
        algorithm: str | None = None,
        decision_type: str | None = None,
        human_override_only: bool = False,
        limit: int = 100,
        *,
        offset: int = 0,
    ) -> list[AIDecision]:
        """
        Query audit trail with filters.

        Use cases:
        - Compliance audits: all decisions for a time period
        - User activity review: all decisions by a user
        - Algorithm performance: all decisions for an algorithm
        - Override analysis: all human interventions

        Args:
            simulation_id: Filter by simulation
            user_id: Filter by user
            algorithm: Filter by algorithm
            decision_type: Filter by decision type
            human_override_only: Only show overridden decisions
            limit: Max results (clamped to MAX_AUDIT_LIMIT)
            offset: Number of records to skip

        Returns:
            List of AIDecision records
        """
        session = _require_db(db)
        if not isinstance(human_override_only, bool):
            raise ValueError("human_override_only must be a boolean")

        validated_limit = min(_require_positive_int(limit, "limit"), MAX_AUDIT_LIMIT)
        validated_offset = _require_non_negative_int(offset, "offset")

        stmt = select(AIDecision).order_by(
            AIDecision.decision_timestamp.desc(), AIDecision.id.desc()
        )

        if simulation_id is not None:
            validated_sim_id = _require_positive_int(simulation_id, "simulation_id")
            stmt = stmt.where(AIDecision.simulation_id == validated_sim_id)
        if user_id is not None:
            validated_user_id = _require_positive_int(user_id, "user_id")
            stmt = stmt.where(AIDecision.user_id == validated_user_id)
        clean_algo = _validate_filter_text(algorithm, "algorithm")
        if clean_algo is not None:
            stmt = stmt.where(AIDecision.algorithm == clean_algo)
        clean_type = _validate_filter_text(decision_type, "decision_type")
        if clean_type is not None:
            stmt = stmt.where(AIDecision.decision_type == clean_type)
        if human_override_only:
            stmt = stmt.where(AIDecision.human_override.is_(True))

        if validated_offset > 0:
            stmt = stmt.offset(validated_offset)
        stmt = stmt.limit(validated_limit)

        result = await session.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def get_override_rate(
        db: AsyncSession,
        algorithm: str | None = None,
        *,
        user_id: int | None = None,
        simulation_id: int | None = None,
    ) -> dict[str, Any]:
        """
        Calculate human override rate for quality monitoring.

        High override rates may indicate:
        - Algorithm producing poor recommendations
        - User trust issues
        - Domain shift (model trained on different data)

        Returns:
            {
                "total_decisions": int,
                "overridden_decisions": int,
                "override_rate": float (0-1),
                "algorithm": str | None,
            }
        """
        session = _require_db(db)
        clean_algo = _validate_filter_text(algorithm, "algorithm")

        stmt = select(
            func.count(AIDecision.id),
            func.coalesce(
                func.sum(case((AIDecision.human_override.is_(True), 1), else_=0)),
                0,
            ),
        )
        if clean_algo is not None:
            stmt = stmt.where(AIDecision.algorithm == clean_algo)
        if user_id is not None:
            validated_user_id = _require_positive_int(user_id, "user_id")
            stmt = stmt.where(AIDecision.user_id == validated_user_id)
        if simulation_id is not None:
            validated_sim_id = _require_positive_int(simulation_id, "simulation_id")
            stmt = stmt.where(AIDecision.simulation_id == validated_sim_id)

        result = await session.execute(stmt)
        raw_total, raw_overridden = result.one()

        total = max(0, int(raw_total or 0))
        overridden = max(0, min(total, int(raw_overridden or 0)))

        return {
            "total_decisions": total,
            "overridden_decisions": overridden,
            "override_rate": overridden / total if total > 0 else 0.0,
            "algorithm": clean_algo,
        }
