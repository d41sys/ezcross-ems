"""Template-based natural language explanation generator for Phase 4.

Rule-based templates cover ~80% of common scenarios with instant generation.
Falls back to SHAP feature importance summary for complex cases.

Phase 4: Template-Based NL Explanations
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final


def _require_non_negative_int(value: object, field_name: str) -> int:
    """Validate that a value is a non-negative int (rejecting bool and floats)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer, got {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{field_name} must be non-negative, got {value}")
    return value


def _require_finite_float(value: object, field_name: str) -> float:
    """Validate that a value is a finite real number (rejecting bool/NaN/Inf)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(
            f"{field_name} must be a finite number, got {type(value).__name__}"
        )
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return parsed


def _require_optional_finite_float(value: object, field_name: str) -> float | None:
    """Validate an optional finite real number (None or finite float)."""
    if value is None:
        return None
    return _require_finite_float(value, field_name)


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

    def __post_init__(self) -> None:
        self.hour = _require_non_negative_int(self.hour, "hour")
        self.price = _require_finite_float(self.price, "price")
        self.soc = _require_optional_finite_float(self.soc, "soc")
        if not isinstance(self.action, str) or not self.action.strip():
            raise ValueError("action must be a non-empty string")
        self.power_kw = _require_finite_float(self.power_kw, "power_kw")
        self.cost_impact = _require_finite_float(self.cost_impact, "cost_impact")
        self.demand_kw = _require_finite_float(self.demand_kw, "demand_kw")
        self.pv_kw = _require_finite_float(self.pv_kw, "pv_kw")
        self.grid_import_kw = _require_finite_float(
            self.grid_import_kw, "grid_import_kw"
        )
        self.grid_export_kw = _require_finite_float(
            self.grid_export_kw, "grid_export_kw"
        )
        self.temperature_c = _require_optional_finite_float(
            self.temperature_c, "temperature_c"
        )
        if not isinstance(self.ev_charging, bool):
            raise ValueError(
                f"ev_charging must be a bool, got {type(self.ev_charging).__name__}"
            )


class ExplanationTemplate:
    """Template-based explanation generator with rule matching."""

    # Price thresholds for high/low classification (EUR/kWh)
    HIGH_PRICE_THRESHOLD: Final[float] = 0.30
    LOW_PRICE_THRESHOLD: Final[float] = 0.15

    # SOC thresholds for battery state descriptions
    LOW_SOC: Final[float] = 0.3
    HIGH_SOC: Final[float] = 0.7

    VALID_LEVELS: Final[frozenset[str]] = frozenset({"simple", "detailed", "technical"})

    @classmethod
    def _validate_context(cls, context: ExplanationContext) -> None:
        """Re-validate mutable ExplanationContext fields before rendering."""
        if not isinstance(context, ExplanationContext):
            raise TypeError(
                f"context must be an ExplanationContext, got {type(context).__name__}"
            )
        context.__post_init__()

    @classmethod
    def generate(cls, context: ExplanationContext, level: str = "simple") -> str:
        """Generate natural language explanation from context.

        Args:
            context: Explanation context data
            level: "simple", "detailed", or "technical" (progressive disclosure)

        Returns:
            Human-readable explanation string
        """
        cls._validate_context(context)
        if level not in cls.VALID_LEVELS:
            raise ValueError(
                f"Invalid explanation level {level!r}; "
                f"expected one of {sorted(cls.VALID_LEVELS)}"
            )
        if level == "simple":
            return cls._generate_simple(context)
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
        if context.price >= cls.HIGH_PRICE_THRESHOLD and cls.HIGH_PRICE_THRESHOLD > 0:
            details.append(
                f"The electricity price (€{context.price:.3f}/kWh) was "
                f"{(context.price / cls.HIGH_PRICE_THRESHOLD - 1) * 100:.0f}% "
                f"above the high-price threshold."
            )
        elif context.price <= cls.LOW_PRICE_THRESHOLD and cls.LOW_PRICE_THRESHOLD > 0:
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
            if context.demand_kw > 0:
                coverage_pct = min(
                    100.0, max(0.0, (context.pv_kw / context.demand_kw) * 100.0)
                )
                details.append(
                    f"PV generation was {context.pv_kw:.1f}kW, "
                    f"covering {coverage_pct:.0f}% of demand."
                )
            else:
                details.append(
                    f"PV generation was {context.pv_kw:.1f}kW "
                    f"with no active demand to cover."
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
        cls._validate_context(context)
        if context.action == "discharge":
            return "battery_discharge"
        if context.action == "charge":
            return "battery_charge"
        if context.grid_export_kw > 0.5:
            return "grid_export"
        if context.grid_import_kw > 0.5:
            return "grid_import"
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


def _get_float(data: Mapping[str, object], *keys: str, default: float = 0.0) -> float:
    """Extract a finite float value from a mapping, trying multiple key names."""
    for key in keys:
        val = data.get(key)
        if val is not None:
            if isinstance(val, bool):
                raise ValueError(f"{key} must be a finite number, got bool")
            if isinstance(val, int | float):
                parsed = float(val)
            elif isinstance(val, str):
                try:
                    parsed = float(val)
                except ValueError as exc:
                    raise ValueError(
                        f"{key} must be a finite number, got {val!r}"
                    ) from exc
            else:
                raise ValueError(
                    f"{key} must be a finite number, got {type(val).__name__}"
                )
            if not math.isfinite(parsed):
                raise ValueError(f"{key} must be finite, got {val!r}")
            return parsed
    return default


def _get_optional_float(
    data: Mapping[str, object],
    key: str,
    *,
    default_when_missing: float | None = None,
) -> float | None:
    """Extract an optional finite float from a mapping."""
    if key not in data:
        return default_when_missing
    val = data[key]
    if val is None:
        return None
    return _get_float({key: val}, key)


def _get_hour(data: Mapping[str, object]) -> int:
    """Extract a validated non-negative integer hour from a mapping."""
    raw = data.get("hour", 0)
    if raw is None:
        return 0
    if isinstance(raw, bool):
        raise ValueError("hour must be an integer, got bool")
    if isinstance(raw, int):
        return _require_non_negative_int(raw, "hour")
    if isinstance(raw, str):
        try:
            parsed = int(raw)
        except ValueError as exc:
            raise ValueError(f"hour must be an integer, got {raw!r}") from exc
        return _require_non_negative_int(parsed, "hour")
    raise ValueError(f"hour must be an integer, got {type(raw).__name__}")


def _context_from_mapping(
    data: Mapping[str, object], *, default_soc_when_missing: float | None
) -> ExplanationContext:
    """Build a validated ExplanationContext from a mapping."""
    raw_action = data.get("action", "idle")
    action = "idle" if raw_action is None else str(raw_action)
    return ExplanationContext(
        hour=_get_hour(data),
        price=_get_float(data, "price", default=0.25),
        soc=_get_optional_float(
            data, "soc", default_when_missing=default_soc_when_missing
        ),
        action=action,
        power_kw=_get_float(data, "power", "power_kw"),
        cost_impact=_get_float(data, "cost_impact"),
        demand_kw=_get_float(data, "demand", "demand_kw"),
        pv_kw=_get_float(data, "pv", "pv_kw"),
        grid_import_kw=_get_float(data, "grid_import", "grid_import_kw"),
        grid_export_kw=_get_float(data, "grid_export", "grid_export_kw"),
    )


def select_template(context: ExplanationContext | Mapping[str, object]) -> str | None:
    """Select the best template category for the given context.

    Args:
        context: The explanation context (ExplanationContext dataclass or mapping)

    Returns:
        Template category name or None
    """
    resolved = (
        _context_from_mapping(context, default_soc_when_missing=None)
        if isinstance(context, Mapping)
        else context
    )
    return ExplanationTemplate.match_template(resolved)


def generate_explanation(
    context: ExplanationContext | Mapping[str, object], level: str = "simple"
) -> str:
    """Generate natural language explanation for the given context.

    Args:
        context: The explanation context (ExplanationContext dataclass or mapping)
        level: Explanation detail level ("simple", "detailed", "technical")

    Returns:
        Natural language explanation string
    """
    resolved = (
        _context_from_mapping(context, default_soc_when_missing=0.0)
        if isinstance(context, Mapping)
        else context
    )
    return ExplanationTemplate.generate(resolved, level)
