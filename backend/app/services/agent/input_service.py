"""Structured input collection.

Extracts values from user messages, validates against typed schemas and
domain registries, and identifies the highest-value missing field.
Treats uploaded text and dataset cells as untrusted data.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from pydantic import ValidationError

from app.schemas.agent import InputCard
from app.services.agent.context_service import ResolvedContext
from app.services.agent.contracts import GatewayEvent, StructuredOutput
from app.services.agent.plan_service import validate_plan_inputs

_MAX_FIELD_NAME_LENGTH: Final[int] = 128
_FORECASTING_RE: Final[re.Pattern[str]] = re.compile(r"\bforecasting\b", re.IGNORECASE)
_OPTIMISATION_RE: Final[re.Pattern[str]] = re.compile(
    r"\boptimi[sz]ation\b", re.IGNORECASE
)


def _is_finite_value(value: Any) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, Mapping):
        return all(_is_finite_value(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return all(_is_finite_value(item) for item in value)
    return True


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


@dataclass(frozen=True)
class CollectorResult:
    """Result of the input collection step."""

    cards: list[InputCard] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    plan_ready: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "cards",
            [card.model_copy(deep=True) for card in self.cards],
        )
        object.__setattr__(self, "questions", list(self.questions))


# Fields in priority order — the first missing one gets asked about
_REQUIRED_FIELDS_ORDER: Final[tuple[tuple[str, str], ...]] = (
    ("service", "Should I run a forecasting or optimisation experiment?"),
    (
        "environment_id",
        "Which environment should I use? Please provide an environment ID.",
    ),
    ("algorithm_ids", "Which algorithms should I use? (e.g. tide, cplex)"),
    ("kpi_ids", "Which KPIs should I optimise for? (e.g. rmse, mae, total_cost_eur)"),
)


class InputCollector:
    """Collects and validates structured experiment inputs.

    Uses the gateway to extract values from conversation context, then
    validates each card against domain rules.
    """

    async def collect(
        self,
        message: str,
        confirmed_cards: Sequence[InputCard],
        authorized_context: ResolvedContext,
        gateway_events: Sequence[GatewayEvent] | None = None,
    ) -> CollectorResult:
        """Extract inputs from message + context, return updated cards + questions."""
        if not isinstance(message, str):
            raise TypeError("message must be a string")
        if not isinstance(authorized_context, ResolvedContext):
            raise TypeError("authorized_context must be a ResolvedContext instance")

        # Start with defensive copies of existing confirmed cards
        cards: dict[str, InputCard] = {
            c.field: c.model_copy(deep=True) for c in confirmed_cards
        }

        # Infer from context — environment ID from authorized context
        if (
            isinstance(authorized_context.environment, Mapping)
            and "environment_id" not in cards
        ):
            env_id = authorized_context.environment.get("id")
            if _is_positive_int(env_id):
                env_name = authorized_context.environment.get("name", "")
                cards["environment_id"] = InputCard(
                    field="environment_id",
                    value=env_id,
                    status="confirmed",
                    label=str(env_name) if env_name is not None else "",
                )

        # Try to extract from gateway structured output (untrusted data)
        if gateway_events:
            for event in gateway_events:
                if not isinstance(event, StructuredOutput):
                    continue
                extracted = event.value
                if not isinstance(extracted, Mapping):
                    continue
                for raw_key, value in extracted.items():
                    if not isinstance(raw_key, str):
                        continue
                    key = raw_key.strip()
                    if not key or len(key) > _MAX_FIELD_NAME_LENGTH:
                        continue
                    if key in cards or value is None or not _is_finite_value(value):
                        continue
                    try:
                        cards[key] = InputCard(
                            field=key,
                            value=copy.deepcopy(value),
                            status="proposed",
                        )
                    except ValidationError:
                        continue

        # Model-free fallback: only infer service when unambiguous
        if "service" not in cards:
            has_forecasting = _FORECASTING_RE.search(message) is not None
            has_optimisation = _OPTIMISATION_RE.search(message) is not None
            if has_forecasting and not has_optimisation:
                cards["service"] = InputCard(
                    field="service", value="forecasting", status="confirmed"
                )
            elif has_optimisation and not has_forecasting:
                cards["service"] = InputCard(
                    field="service", value="optimisation", status="confirmed"
                )

        card_list = list(cards.values())

        # Find missing required fields
        missing = validate_plan_inputs(
            [c.model_dump() for c in card_list],
        )

        # Ask about the highest-priority missing field
        questions: list[str] = []
        for field_name, question_text in _REQUIRED_FIELDS_ORDER:
            if field_name in missing:
                questions.append(question_text)
                break  # One question at a time

        plan_ready = len(missing) == 0

        return CollectorResult(
            cards=card_list,
            questions=questions,
            plan_ready=plan_ready,
        )
