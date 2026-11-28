"""Structured input collection.

Extracts values from user messages, validates against typed schemas and
domain registries, and identifies the highest-value missing field.
Treats uploaded text and dataset cells as untrusted data.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.schemas.agent import InputCard
from app.services.agent.context_service import ResolvedContext
from app.services.agent.contracts import GatewayEvent, StructuredOutput
from app.services.agent.plan_service import validate_plan_inputs


@dataclass(frozen=True)
class CollectorResult:
    """Result of the input collection step."""

    cards: list[InputCard] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    plan_ready: bool = False


# Fields in priority order — the first missing one gets asked about
_REQUIRED_FIELDS_ORDER: list[tuple[str, str]] = [
    ("service", "Should I run a forecasting or optimisation experiment?"),
    (
        "environment_id",
        "Which environment should I use? Please provide an environment ID.",
    ),
    ("algorithm_ids", "Which algorithms should I use? (e.g. tide, cplex)"),
    ("kpi_ids", "Which KPIs should I optimise for? (e.g. rmse, mae, cost_saving)"),
]


class InputCollector:
    """Collects and validates structured experiment inputs.

    Uses the gateway to extract values from conversation context, then
    validates each card against domain rules.
    """

    async def collect(
        self,
        message: str,
        confirmed_cards: tuple[InputCard, ...],
        authorized_context: ResolvedContext,
        gateway_events: list[GatewayEvent] | None = None,
    ) -> CollectorResult:
        """Extract inputs from message + context, return updated cards + questions."""
        # Start with existing confirmed cards
        cards: dict[str, InputCard] = {c.field: c for c in confirmed_cards}

        # Infer from context — environment ID from authorized context
        if authorized_context.environment is not None and "environment_id" not in cards:
            cards["environment_id"] = InputCard(
                field="environment_id",
                value=authorized_context.environment["id"],
                status="confirmed",
                label=authorized_context.environment["name"],
            )

        # Try to extract from gateway structured output
        if gateway_events:
            for event in gateway_events:
                if isinstance(event, StructuredOutput):
                    extracted = event.value
                    for key, value in extracted.items():
                        if key not in cards and value is not None:
                            cards[key] = InputCard(
                                field=key,
                                value=value,
                                status="proposed",
                            )

        # Simple keyword extraction from message text (model-free fallback)
        lower_msg = message.lower()
        if "forecasting" in lower_msg and "service" not in cards:
            cards["service"] = InputCard(
                field="service", value="forecasting", status="confirmed"
            )
        elif "optimisation" in lower_msg and "service" not in cards:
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
