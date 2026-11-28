"""Template-based natural language explanation generator for Phase 4.

Rule-based templates cover ~80% of common scenarios with instant generation.
Falls back to SHAP feature importance summary for complex cases.

Phase 4: Template-Based NL Explanations
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class ExplanationContext:
    """Context data for template rendering."""

    hour: int
    price: float
    soc: float | None
    action: str  # "charge", "discharge", "idle"
    power_kw: float
    cost_impact: float
    demand_kw: float
    pv_kw: float
    grid_import_kw: float
    grid_export_kw: float
    temperature_c: float | None = None
    ev_charging: bool = False


class ExplanationTemplate:
    """Template-based explanation generator with rule matching."""

    # Price thresholds for high/low classification (EUR/kWh)
    HIGH_PRICE_THRESHOLD = 0.30
    LOW_PRICE_THRESHOLD = 0.15

    # SOC thresholds for battery state descriptions
    LOW_SOC = 0.3
    HIGH_SOC = 0.7

    @classmethod
    def generate(cls, context: ExplanationContext, level: str = "simple") -> str:
        """Generate natural language explanation from context.

        Args:
            context: Explanation context data
            level: "simple" or "detailed" (progressive disclosure)

        Returns:
            Human-readable explanation string
        """
        if level == "simple":
            return cls._generate_simple(context)
        else:
            return cls._generate_detailed(context)

    @classmethod
    def _generate_simple(cls, context: ExplanationContext) -> str:
        """Generate simple one-sentence explanation."""
        templates = []

        # Battery discharge templates (high-value actions)
        if context.action == "discharge" and context.soc is not None:
            if context.price >= cls.HIGH_PRICE_THRESHOLD:
                templates.append(
                    f"At {context.hour}:00, the battery discharged "
                    f"{context.power_kw:.1f}kW because electricity "
                    f"prices were high (€{context.price:.3f}/kWh), "
                    f"saving €{abs(context.cost_impact):.2f}."
                )
            elif context.demand_kw > context.pv_kw:
                templates.append(
                    f"At {context.hour}:00, the battery discharged "
                    f"{context.power_kw:.1f}kW to cover the demand "
                    f"shortfall ({context.demand_kw:.1f}kW demand, "
                    f"{context.pv_kw:.1f}kW PV generation)."
                )
            else:
                templates.append(
                    f"At {context.hour}:00, the battery discharged "
                    f"{context.power_kw:.1f}kW with SOC at "
                    f"{context.soc:.0%}."
                )

        # Battery charge templates
        elif context.action == "charge" and context.soc is not None:
            if context.price <= cls.LOW_PRICE_THRESHOLD:
                templates.append(
                    f"At {context.hour}:00, the battery charged "
                    f"{context.power_kw:.1f}kW because electricity "
                    f"prices were low (€{context.price:.3f}/kWh), "
                    f"storing cheap energy for later use."
                )
            elif context.pv_kw > context.demand_kw:
                excess_pv = context.pv_kw - context.demand_kw
                templates.append(
                    f"At {context.hour}:00, the battery charged "
                    f"{context.power_kw:.1f}kW from excess PV "
                    f"generation ({excess_pv:.1f}kW surplus), "
                    f"maximizing self-consumption."
                )
            else:
                templates.append(
                    f"At {context.hour}:00, the battery charged "
                    f"{context.power_kw:.1f}kW with SOC at "
                    f"{context.soc:.0%}."
                )

        # Grid export templates
        elif context.grid_export_kw > 0.5:
            if context.pv_kw > context.demand_kw:
                templates.append(
                    f"At {context.hour}:00, "
                    f"{context.grid_export_kw:.1f}kW was exported "
                    f"to the grid from excess PV generation "
                    f"({context.pv_kw:.1f}kW PV, "
                    f"{context.demand_kw:.1f}kW demand), "
                    f"earning €{abs(context.cost_impact):.2f}."
                )
            else:
                templates.append(
                    f"At {context.hour}:00, "
                    f"{context.grid_export_kw:.1f}kW was exported "
                    f"to the grid."
                )

        # Grid import templates
        elif context.grid_import_kw > 0.5:
            if context.demand_kw > context.pv_kw:
                shortfall = context.demand_kw - context.pv_kw
                templates.append(
                    f"At {context.hour}:00, "
                    f"{context.grid_import_kw:.1f}kW was imported "
                    f"from the grid to cover demand shortfall "
                    f"({shortfall:.1f}kW needed, "
                    f"{context.pv_kw:.1f}kW from PV)."
                )
            else:
                templates.append(
                    f"At {context.hour}:00, "
                    f"{context.grid_import_kw:.1f}kW was imported "
                    f"from the grid at €{context.price:.3f}/kWh."
                )

        # Battery idle / no significant action
        else:
            if context.soc is not None:
                templates.append(
                    f"At {context.hour}:00, the battery remained "
                    f"idle with SOC at {context.soc:.0%}. "
                    f"Demand ({context.demand_kw:.1f}kW) was "
                    f"balanced by PV ({context.pv_kw:.1f}kW)."
                )
            else:
                templates.append(
                    f"At {context.hour}:00, demand "
                    f"({context.demand_kw:.1f}kW) was balanced by "
                    f"PV ({context.pv_kw:.1f}kW) and grid."
                )

        # Return first matching template (highest priority)
        return templates[0] if templates else cls._fallback_explanation(context)

    @classmethod
    def _generate_detailed(cls, context: ExplanationContext) -> str:
        """Generate detailed multi-sentence explanation."""
        simple = cls._generate_simple(context)

        # Add context details
        details = []

        # Price context
        if context.price >= cls.HIGH_PRICE_THRESHOLD:
            details.append(
                f"The electricity price (€{context.price:.3f}/kWh) was "
                f"{(context.price / cls.HIGH_PRICE_THRESHOLD - 1) * 100:.0f}% "
                f"above the high-price threshold."
            )
        elif context.price <= cls.LOW_PRICE_THRESHOLD:
            details.append(
                f"The electricity price (€{context.price:.3f}/kWh) was "
                f"{(1 - context.price / cls.LOW_PRICE_THRESHOLD) * 100:.0f}% "
                f"below the low-price threshold."
            )

        # Battery state context
        if context.soc is not None:
            if context.soc <= cls.LOW_SOC:
                details.append(
                    f"Battery state of charge was low ({context.soc:.0%}), "
                    f"limiting discharge capacity."
                )
            elif context.soc >= cls.HIGH_SOC:
                details.append(
                    f"Battery state of charge was high ({context.soc:.0%}), "
                    f"limiting additional charging."
                )

        # PV generation context
        if context.pv_kw > 0:
            details.append(
                f"PV generation was {context.pv_kw:.1f}kW, "
                f"covering {min(100, (context.pv_kw / context.demand_kw * 100)):.0f}% "
                f"of demand."
            )

        # Cost impact context
        if abs(context.cost_impact) > 0.01:
            if context.cost_impact < 0:
                details.append(
                    f"This action saved €{abs(context.cost_impact):.2f} this hour."
                )
            else:
                details.append(
                    f"This action cost €{context.cost_impact:.2f} this hour."
                )

        # Combine simple explanation with details
        if details:
            return simple + " " + " ".join(details)
        else:
            return simple

    @classmethod
    def _fallback_explanation(cls, context: ExplanationContext) -> str:
        """Fallback when no template matches (should be rare)."""
        return (
            f"At {context.hour}:00, the system balanced "
            f"{context.demand_kw:.1f}kW demand with "
            f"{context.pv_kw:.1f}kW PV generation and "
            f"{context.grid_import_kw:.1f}kW grid import, "
            f"costing €{context.cost_impact:.2f}."
        )

    @classmethod
    def match_template(cls, context: ExplanationContext) -> str | None:
        """Determine which template category matches this context.

        Returns:
            Template category name or None if no match
        """
        if context.action == "discharge":
            return "battery_discharge"
        elif context.action == "charge":
            return "battery_charge"
        elif context.grid_export_kw > 0.5:
            return "grid_export"
        elif context.grid_import_kw > 0.5:
            return "grid_import"
        else:
            return "balanced"

    @classmethod
    def get_template_coverage(cls) -> dict[str, str]:
        """Return metadata about template coverage.

        Returns:
            Dictionary with template categories and descriptions
        """
        return {
            "battery_discharge": "Battery discharges to grid or load",
            "battery_charge": "Battery charges from PV or grid",
            "grid_export": "Excess PV exported to grid",
            "grid_import": "Grid import to cover demand",
            "balanced": "Demand balanced without major actions",
            "coverage_target_pct": "80",
            "fallback": "SHAP feature importance summary",
        }


def _get_float(data: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    """Extract a float value from a dict, trying multiple key names."""
    for key in keys:
        val = data.get(key)
        if val is not None:
            return float(val)
    return default


def select_template(context: ExplanationContext | dict[str, Any]) -> str | None:
    """Select the best template category for the given context.

    Args:
        context: The explanation context (ExplanationContext dataclass or dict)

    Returns:
        Template category name or None
    """
    # Convert dict to ExplanationContext if needed
    if isinstance(context, dict):
        context = ExplanationContext(
            hour=int(context.get("hour", 0)),
            price=_get_float(context, "price", default=0.25),
            soc=context.get("soc"),
            action=str(context.get("action", "idle")),
            power_kw=_get_float(context, "power", "power_kw"),
            cost_impact=_get_float(context, "cost_impact"),
            demand_kw=_get_float(context, "demand", "demand_kw"),
            pv_kw=_get_float(context, "pv", "pv_kw"),
            grid_import_kw=_get_float(context, "grid_import", "grid_import_kw"),
            grid_export_kw=_get_float(context, "grid_export", "grid_export_kw"),
        )
    return ExplanationTemplate.match_template(context)


def generate_explanation(
    context: ExplanationContext | dict[str, Any], level: str = "simple"
) -> str:
    """Generate natural language explanation for the given context.

    Args:
        context: The explanation context (ExplanationContext dataclass or dict)
        level: Explanation detail level ("simple", "detailed", "technical")

    Returns:
        Natural language explanation string
    """
    # Convert dict to ExplanationContext if needed
    if isinstance(context, dict):
        context = ExplanationContext(
            hour=int(context.get("hour", 0)),
            price=_get_float(context, "price", default=0.25),
            soc=context.get("soc", 0.0),
            action=str(context.get("action", "idle")),
            power_kw=_get_float(context, "power", "power_kw"),
            cost_impact=_get_float(context, "cost_impact"),
            demand_kw=_get_float(context, "demand", "demand_kw"),
            pv_kw=_get_float(context, "pv", "pv_kw"),
            grid_import_kw=_get_float(context, "grid_import", "grid_import_kw"),
            grid_export_kw=_get_float(context, "grid_export", "grid_export_kw"),
        )
    return ExplanationTemplate.generate(context, level)
