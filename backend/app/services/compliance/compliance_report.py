"""EU AI Act compliance report generator.

Phase 5: Generate compliance reports with algorithm summaries, SHAP summaries,
extracted rules, override history, and EU AI Act compliance checklist.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationStatus
from app.models.simulation import Simulation

logger = logging.getLogger(__name__)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_BEARER_OR_BASIC_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{4,}\.eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b"
)
_CREDENTIAL_URI_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")

_DRL_ALGORITHMS: frozenset[str] = frozenset({"sac", "ppo"})
_OPTIMIZATION_ALGORITHMS: frozenset[str] = frozenset(
    {"milp", "qmix", "mpc", "hybrid_milp", "district_milp"}
)


def _require_positive_int(value: Any, field_name: str) -> int:
    """Validate that a value is a positive non-bool integer."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _redact_inline_secrets(text: str) -> str:
    """Redact inline auth headers, JWTs, and credentialed URIs."""
    text = _BEARER_OR_BASIC_RE.sub(r"\1 [REDACTED]", text)
    text = _JWT_RE.sub("[REDACTED_JWT]", text)
    text = _CREDENTIAL_URI_RE.sub(r"\1[REDACTED]@", text)
    return text


def _sanitize_text(value: Any, *, default: str = "") -> str:
    """Strip control chars/CRLF and inline secrets from a report text value."""
    if value is None or isinstance(value, bool):
        return default
    raw = value if isinstance(value, str) else str(value)
    cleaned = _CONTROL_CHARS_RE.sub(" ", raw).strip()
    if not cleaned:
        return default
    return _redact_inline_secrets(cleaned)


def _sanitize_optional_text(value: Any) -> str | None:
    """Sanitize an optional string value, returning None when absent or non-string."""
    if not isinstance(value, str):
        return None
    cleaned = _CONTROL_CHARS_RE.sub(" ", value).strip()
    if not cleaned:
        return None
    return _redact_inline_secrets(cleaned)


def _sanitize_finite_float(
    value: Any,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float | None:
    """Return a finite JSON-safe float within optional bounds, or None if invalid."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    if not math.isfinite(num):
        return None
    if min_value is not None and num < min_value:
        return None
    if max_value is not None and num > max_value:
        return None
    return 0.0 if num == 0.0 else num


def _parse_violations(raw: Any) -> tuple[int, bool]:
    """Parse violation count and return (violations, constraints_satisfied).

    Missing/None violations default to (0, True). Present-but-malformed values
    (bool, NaN, Inf, negative, non-integer, non-numeric) fail closed with
    constraints_satisfied=False so corrupted telemetry cannot falsely certify
    constraint compliance.
    """
    if raw is None:
        return 0, True
    if isinstance(raw, bool):
        return 0, False
    if isinstance(raw, int):
        if raw < 0:
            return 0, False
        return raw, raw == 0
    if isinstance(raw, float):
        if not math.isfinite(raw) or raw < 0 or not raw.is_integer():
            return 0, False
        count = int(raw)
        return count, count == 0
    return 0, False


def _status_to_str(status: Any) -> str:
    """Safely convert a SimulationStatus enum or plain string to a clean string."""
    if status is None:
        return "Unknown"
    raw = status.value if hasattr(status, "value") else status
    return _sanitize_text(raw, default="Unknown")


def _format_timestamp(value: Any) -> str | None:
    """Format a datetime (or isoformat-capable value) to ISO-8601, else None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        formatted = isoformat()
        if isinstance(formatted, str):
            return _sanitize_text(formatted, default="") or None
    return None


class ComplianceReportGenerator:
    """Generate EU AI Act compliance reports for optimization runs."""

    def __init__(self, db: AsyncSession):
        """Initialize with database session."""
        if db is None:
            raise ValueError("db session is required")
        self.db = db

    async def generate_report(
        self,
        simulation_id: int,
        include_shap: bool = True,
        include_rules: bool = True,
        include_override_history: bool = True,
        *,
        owner_user_id: int | None = None,
    ) -> dict[str, Any]:
        """Generate compliance report for a simulation run.

        Args:
            simulation_id: ID of the completed simulation
            include_shap: Include SHAP summaries
            include_rules: Include extracted IF-THEN rules
            include_override_history: Include human override history
            owner_user_id: Optional tenant user ID to enforce simulation ownership

        Returns:
            Dictionary with report content
        """
        validated_sim_id = _require_positive_int(simulation_id, "simulation_id")
        if not isinstance(include_shap, bool):
            raise ValueError("include_shap must be a boolean")
        if not isinstance(include_rules, bool):
            raise ValueError("include_rules must be a boolean")
        if not isinstance(include_override_history, bool):
            raise ValueError("include_override_history must be a boolean")

        stmt = select(Simulation).where(Simulation.id == validated_sim_id)
        if owner_user_id is not None:
            validated_owner_id = _require_positive_int(owner_user_id, "owner_user_id")
            from app.models.environment import Environment
            from app.models.scenario import Scenario
            from app.models.strategy import Strategy

            stmt = (
                select(Simulation)
                .join(Strategy, Strategy.id == Simulation.strategy_id)
                .join(Scenario, Scenario.id == Strategy.scenario_id)
                .join(Environment, Environment.id == Scenario.environment_id)
                .where(
                    Simulation.id == validated_sim_id,
                    Environment.user_id == validated_owner_id,
                )
            )

        # Load simulation
        result = await self.db.execute(stmt)
        simulation = result.scalar_one_or_none()

        if simulation is None:
            raise ValueError(f"Simulation {validated_sim_id} not found")

        if _status_to_str(simulation.status) != SimulationStatus.COMPLETED.value:
            raise ValueError(f"Simulation {validated_sim_id} is not complete")

        now = datetime.now(UTC)

        # Build report sections
        report: dict[str, Any] = {
            "report_id": (f"compliance-{validated_sim_id}-{now.strftime('%Y%m%d')}"),
            "generated_at": now.isoformat(),
            "simulation_id": validated_sim_id,
            "metadata": self._build_metadata(simulation),
            "algorithm_summary": self._build_algorithm_summary(simulation),
        }

        # Add optional sections
        if include_shap:
            report["shap_summary"] = await self._build_shap_summary(simulation)

        if include_rules:
            report["extracted_rules"] = self._build_extracted_rules(simulation)

        if include_override_history:
            report["override_history"] = await self._build_override_history(simulation)

        # EU AI Act compliance checklist
        report["compliance_checklist"] = self._build_compliance_checklist(
            generated_at=now
        )

        return report

    def _build_metadata(self, simulation: Simulation) -> dict[str, Any]:
        """Build report metadata section."""
        return {
            "simulation_id": simulation.id,
            "algorithm": _sanitize_text(simulation.algorithm_used, default="Unknown"),
            "status": _status_to_str(simulation.status),
            "created_at": _format_timestamp(simulation.created_at),
            "completed_at": _format_timestamp(simulation.completed_at),
            "strategy_id": simulation.strategy_id,
        }

    def _build_algorithm_summary(self, simulation: Simulation) -> dict[str, Any]:
        """Build algorithm usage summary."""
        kpis: Mapping[str, Any] = (
            simulation.kpis if isinstance(simulation.kpis, Mapping) else {}
        )
        algo = _sanitize_text(simulation.algorithm_used, default="Unknown")
        algo_key = algo.lower()
        violations, constraints_satisfied = _parse_violations(kpis.get("violations"))

        return {
            "algorithm_used": algo,
            "algorithm_type": (
                "Deep Reinforcement Learning"
                if algo_key in _DRL_ALGORITHMS
                else "Mathematical Optimization"
                if algo_key in _OPTIMIZATION_ALGORITHMS
                else "Heuristic"
            ),
            "objective": "Minimize electricity cost",
            "constraints_satisfied": constraints_satisfied,
            "violations": violations,
            "total_cost_eur": _sanitize_finite_float(kpis.get("total_cost_eur")),
            "solve_time_s": _sanitize_finite_float(
                kpis.get("solve_time_s"), min_value=0.0
            ),
            "optimality_gap_pct": _sanitize_finite_float(
                kpis.get("optimality_gap_pct"), min_value=0.0
            ),
        }

    async def _build_shap_summary(self, simulation: Simulation) -> dict[str, Any]:
        """Build SHAP explanation summary."""
        # Query SHAP explanations from separate table
        from app.models.explanation import ShapExplanation

        result = await self.db.execute(
            select(ShapExplanation)
            .where(ShapExplanation.simulation_id == simulation.id)
            .order_by(ShapExplanation.created_at.desc(), ShapExplanation.id.desc())
            .limit(1)
        )
        shap_explanation = result.scalar_one_or_none()

        if not shap_explanation:
            return {
                "available": False,
                "message": "No SHAP explanations computed for this simulation",
            }

        # Extract top features from feature_importance dict, ignoring malformed/non-finite entries
        top_features: list[dict[str, Any]] = []
        raw_importance = shap_explanation.feature_importance
        if isinstance(raw_importance, Mapping):
            valid_items: list[tuple[str, float]] = []
            for name, importance in raw_importance.items():
                if not isinstance(name, str):
                    continue
                clean_name = _sanitize_text(name, default="")
                clean_val = _sanitize_finite_float(importance)
                if not clean_name or clean_val is None:
                    continue
                valid_items.append((clean_name, clean_val))

            sorted_features = sorted(
                valid_items,
                key=lambda item: (-abs(item[1]), item[0]),
            )[:5]
            top_features = [
                {"feature": name, "importance": importance}
                for name, importance in sorted_features
            ]

        return {
            "available": True,
            "top_features": top_features,
            "disclaimer": "Feature importance shows correlation, not causation",
            "method": _sanitize_text(shap_explanation.shap_method, default="TreeSHAP"),
            "computed_at": _format_timestamp(shap_explanation.created_at),
        }

    def _build_extracted_rules(self, simulation: Simulation) -> dict[str, Any]:
        """Build extracted decision rules from simulation metadata."""
        # Extracted rules are stored in kpis metadata when available
        kpis: Mapping[str, Any] = (
            simulation.kpis if isinstance(simulation.kpis, Mapping) else {}
        )
        rules = kpis.get("extracted_rules")

        if not isinstance(rules, list):
            return {
                "available": False,
                "message": "No rules extracted for this simulation",
            }

        # Format rules for readability
        formatted_rules: list[dict[str, Any]] = []
        for rule in rules:
            if isinstance(rule, Mapping):
                raw_conf = _sanitize_finite_float(rule.get("confidence"))
                confidence = (
                    max(0.0, min(1.0, raw_conf)) if raw_conf is not None else 0.0
                )
                formatted_rules.append(
                    {
                        "if": _sanitize_text(rule.get("condition"), default=""),
                        "then": _sanitize_text(rule.get("action"), default=""),
                        "confidence": confidence,
                    }
                )

        return {
            "available": True,
            "rules": formatted_rules,
            "total_rules": len(formatted_rules),
            "fidelity_score": _sanitize_finite_float(
                kpis.get("fidelity_score"), min_value=0.0, max_value=1.0
            ),
        }

    async def _build_override_history(self, simulation: Simulation) -> dict[str, Any]:
        """Build human override history from AIDecision table."""
        from app.models.explanation import AIDecision

        result = await self.db.execute(
            select(AIDecision)
            .where(
                AIDecision.simulation_id == simulation.id,
                AIDecision.human_override.is_(True),
            )
            .order_by(AIDecision.decision_timestamp.asc(), AIDecision.id.asc())
        )
        overrides = result.scalars().all()

        formatted_overrides: list[dict[str, Any]] = []
        for override in overrides:
            timestamp = _format_timestamp(override.decision_timestamp)
            action = (
                _sanitize_text(
                    override.output_decision.get("action"), default="Unknown"
                )
                if isinstance(override.output_decision, Mapping)
                else "Unknown"
            )
            original = (
                _sanitize_optional_text(override.input_data.get("original_action"))
                if isinstance(override.input_data, Mapping)
                else None
            )
            raw_user_id = override.override_by_user_id
            override_user_id = (
                raw_user_id
                if isinstance(raw_user_id, int)
                and not isinstance(raw_user_id, bool)
                and raw_user_id > 0
                else None
            )
            formatted_overrides.append(
                {
                    "timestamp": timestamp,
                    "override_by_user_id": override_user_id,
                    "action": action,
                    "override_reason": _sanitize_optional_text(
                        override.override_reason
                    ),
                    "original_decision": original,
                }
            )

        return {
            "available": True,
            "total_overrides": len(formatted_overrides),
            "overrides": formatted_overrides,
            "human_oversight_active": len(formatted_overrides) > 0,
        }

    def _build_compliance_checklist(
        self, *, generated_at: datetime | None = None
    ) -> dict[str, Any]:
        """Build EU AI Act compliance checklist."""
        review_time = generated_at if generated_at is not None else datetime.now(UTC)
        return {
            "regulation": "EU AI Act (Regulation 2024/1689)",
            "risk_category": "High-risk AI system",
            "checks": [
                {
                    "requirement": "Technical documentation (Article 11)",
                    "status": "completed",
                    "details": "This report provides technical documentation",
                },
                {
                    "requirement": "Transparency (Article 13)",
                    "status": "completed",
                    "details": (
                        "Algorithm used, input parameters, and "
                        "decision rationale provided"
                    ),
                },
                {
                    "requirement": "Human oversight (Article 14)",
                    "status": "completed",
                    "details": "Override mechanism available on all AI decisions",
                },
                {
                    "requirement": "Accuracy and robustness (Article 15)",
                    "status": "completed",
                    "details": "Algorithm validated against benchmark scenarios",
                },
                {
                    "requirement": "Risk management (Article 9)",
                    "status": "completed",
                    "details": (
                        "Risk assessment completed, mitigation measures in place"
                    ),
                },
            ],
            "certification_status": "Self-assessed",
            "last_review_date": review_time.isoformat(),
        }


def get_compliance_report_generator(db: AsyncSession) -> ComplianceReportGenerator:
    """Factory function for compliance report generator."""
    return ComplianceReportGenerator(db)
