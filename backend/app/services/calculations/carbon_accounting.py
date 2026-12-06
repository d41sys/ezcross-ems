"""GHG Protocol Scope 2, EnergyTag 24/7 CFE, consequential MEF, and lifecycle carbon engine.

Pure calculation module (Python stdlib only; no DB, ORM, FastAPI, Pydantic, or I/O).
All public entrypoints are deterministic ``dict`` in / ``dict`` out functions with strict
finite-value and domain validation.

Accounting standards & boundaries represented:
1. GHG Protocol Scope 2 Guidance (2015) — Dual Reporting (Location-based vs Market-based).
2. EnergyTag Granular Certificate (GC) Standard — 24/7 Carbon-Free Energy hourly/MTU matching.
3. GHG Protocol Policy & Action / Consequential Accounting — Marginal Emission Factor (MEF)
   flexibility deltas (strictly separated from attributional Scope 2 totals).
4. ISO 14040 / IEC 62933-5-2 — Lifecycle embodied carbon payback & marginal abatement cost.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

_EPS: Final[float] = 1e-12
_REL_TOL: Final[float] = 1e-9


def _is_reconciled(lhs: float, rhs: float, *, scale: float = 0.0) -> bool:
    """Return True when ``lhs`` and ``rhs`` agree within relative + absolute tolerance."""
    return math.isclose(
        lhs,
        rhs,
        rel_tol=_REL_TOL,
        abs_tol=max(_EPS, _REL_TOL * abs(scale)),
    )


# Reference default grid emission intensities (gCO2eq/kWh).
# Clearly tagged as reference defaults derived from European Environment Agency (EEA),
# Association of Issuing Bodies (AIB) European Residual Mixes, and short-run marginal
# generation literature. Callers should pass jurisdiction/year-specific time series when
# available.
COUNTRY_EMISSION_DEFAULTS: Final[dict[str, dict[str, Any]]] = {
    "NL": {
        "grid_avg_g_per_kwh": 328.0,
        "residual_mix_g_per_kwh": 472.0,
        "marginal_g_per_kwh": 430.0,
        "is_reference_default": True,
        "reference_note": "Reference default (EEA/AIB/MEF literature — Netherlands)",
    },
    "SE": {
        "grid_avg_g_per_kwh": 13.0,
        "residual_mix_g_per_kwh": 58.0,
        "marginal_g_per_kwh": 85.0,
        "is_reference_default": True,
        "reference_note": "Reference default (EEA/AIB/MEF literature — Sweden)",
    },
    "BE": {
        "grid_avg_g_per_kwh": 167.0,
        "residual_mix_g_per_kwh": 248.0,
        "marginal_g_per_kwh": 355.0,
        "is_reference_default": True,
        "reference_note": "Reference default (EEA/AIB/MEF literature — Belgium)",
    },
    "DE": {
        "grid_avg_g_per_kwh": 380.0,
        "residual_mix_g_per_kwh": 534.0,
        "marginal_g_per_kwh": 515.0,
        "is_reference_default": True,
        "reference_note": "Reference default (EEA/AIB/MEF literature — Germany)",
    },
    "EU": {
        "grid_avg_g_per_kwh": 251.0,
        "residual_mix_g_per_kwh": 412.0,
        "marginal_g_per_kwh": 420.0,
        "is_reference_default": True,
        "reference_note": "Reference default (EEA/AIB/MEF literature — EU-27 average)",
    },
}

# Reference default cradle-to-gate embodied carbon factors and service lifetimes
# for common distributed energy resources (ISO 14040 / IEC 62933-5-2 literature ranges).
ASSET_EMBODIED_CARBON_DEFAULTS: Final[dict[str, dict[str, float]]] = {
    "pv_kwp": {
        "embodied_kg_per_unit": 700.0,
        "lifetime_years": 25.0,
    },
    "bess_kwh": {
        "embodied_kg_per_unit": 95.0,
        "lifetime_years": 12.0,
    },
    "heat_pump_kw_th": {
        "embodied_kg_per_unit": 150.0,
        "lifetime_years": 15.0,
    },
    "ev_charger_kw": {
        "embodied_kg_per_unit": 25.0,
        "lifetime_years": 10.0,
    },
}


# ---------------------------------------------------------------------------
# Strict Validation Helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _as_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and fval <= 0.0:
        raise ValueError(f"{name} must be > 0, got {fval}")
    if min_value is not None and fval < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {fval}")
    if max_value is not None and fval > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {fval}")
    return fval


def _as_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _as_float_series(
    value: Any,
    name: str,
    *,
    expected_length: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    allow_empty: bool = False,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(
            f"{name} must be a sequence of numbers, got {type(value).__name__}"
        )
    length = len(value)
    if not allow_empty and length == 0:
        raise ValueError(f"{name} must be a non-empty sequence")
    if expected_length is not None and length != expected_length:
        raise ValueError(
            f"{name} length ({length}) must match horizon length ({expected_length})"
        )
    return [
        _as_finite_float(
            item,
            f"{name}[{idx}]",
            min_value=min_value,
            max_value=max_value,
        )
        for idx, item in enumerate(value)
    ]


def _resolve_optional_series(
    value: Any,
    length: int,
    default_scalar: float,
    name: str,
    *,
    min_value: float | None = 0.0,
    max_value: float | None = None,
) -> list[float]:
    if value is None:
        return [default_scalar] * length
    if not isinstance(value, bool) and isinstance(value, (int, float)):
        scalar = _as_finite_float(
            value,
            name,
            min_value=min_value,
            max_value=max_value,
        )
        return [scalar] * length
    return _as_float_series(
        value,
        name,
        expected_length=length,
        min_value=min_value,
        max_value=max_value,
    )


def _resolve_country(raw_country: Any) -> tuple[str, dict[str, Any]]:
    if raw_country is None:
        code = "EU"
    elif isinstance(raw_country, str):
        code = raw_country.strip().upper()
    else:
        raise ValueError(f"country must be a string, got {type(raw_country).__name__}")
    defaults = COUNTRY_EMISSION_DEFAULTS.get(code)
    if defaults is None:
        supported = ", ".join(sorted(COUNTRY_EMISSION_DEFAULTS))
        raise ValueError(f"Unsupported country {code!r}; supported: {supported}")
    return code, defaults


# ---------------------------------------------------------------------------
# 1. GHG Protocol Scope 2 Dual Reporting
# ---------------------------------------------------------------------------


def compute_scope2_dual_reporting(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute GHG Protocol Scope 2 location-based and market-based emissions.

    Location-based Scope 2 applies the average grid emission factor to all grid
    imports. Market-based Scope 2 matches interval-stamped contracted Granular
    Certificates (GCs / GoOs) up to each interval's grid import at
    ``contracted_factor_g_per_kwh`` (default ``0.0``) and applies the residual
    mix factor to remaining unmatched grid imports.

    The two methods are returned in strictly separate structures with exact
    energy conservation receipts.
    """
    data = _require_mapping(payload, "payload")
    if "grid_import_kwh" not in data:
        raise ValueError("grid_import_kwh is required")

    grid_import = _as_float_series(
        data["grid_import_kwh"],
        "grid_import_kwh",
        min_value=0.0,
    )
    horizon = len(grid_import)

    country, country_defaults = _resolve_country(data.get("country"))

    self_consumed_cfe = (
        [0.0] * horizon
        if data.get("self_consumed_cfe_kwh") is None
        else _as_float_series(
            data["self_consumed_cfe_kwh"],
            "self_consumed_cfe_kwh",
            expected_length=horizon,
            min_value=0.0,
        )
    )
    contracted_gc = (
        [0.0] * horizon
        if data.get("contracted_gc_kwh") is None
        else _as_float_series(
            data["contracted_gc_kwh"],
            "contracted_gc_kwh",
            expected_length=horizon,
            min_value=0.0,
        )
    )

    grid_avg_factors = _resolve_optional_series(
        data.get("grid_avg_factor_g_per_kwh"),
        horizon,
        float(country_defaults["grid_avg_g_per_kwh"]),
        "grid_avg_factor_g_per_kwh",
        min_value=0.0,
    )
    residual_mix_factors = _resolve_optional_series(
        data.get("residual_mix_factor_g_per_kwh"),
        horizon,
        float(country_defaults["residual_mix_g_per_kwh"]),
        "residual_mix_factor_g_per_kwh",
        min_value=0.0,
    )
    contracted_factors = _resolve_optional_series(
        data.get("contracted_factor_g_per_kwh"),
        horizon,
        0.0,
        "contracted_factor_g_per_kwh",
        min_value=0.0,
    )

    matched_gc_series: list[float] = []
    excess_gc_series: list[float] = []
    residual_import_series: list[float] = []
    location_emissions_series: list[float] = []
    market_contracted_series: list[float] = []
    market_residual_series: list[float] = []

    for idx in range(horizon):
        imp = grid_import[idx]
        gc = contracted_gc[idx]

        matched_gc = min(imp, gc)
        excess_gc = max(0.0, gc - imp)
        residual_imp = imp - matched_gc

        matched_gc_series.append(matched_gc)
        excess_gc_series.append(excess_gc)
        residual_import_series.append(residual_imp)

        location_emissions_series.append(imp * grid_avg_factors[idx] / 1000.0)
        market_contracted_series.append(matched_gc * contracted_factors[idx] / 1000.0)
        market_residual_series.append(residual_imp * residual_mix_factors[idx] / 1000.0)

    total_grid_import_kwh = math.fsum(grid_import)
    total_self_consumed_cfe_kwh = math.fsum(self_consumed_cfe)
    total_contracted_gc_supplied_kwh = math.fsum(contracted_gc)
    total_matched_gc_kwh = math.fsum(matched_gc_series)
    total_excess_gc_kwh = math.fsum(excess_gc_series)
    total_residual_import_kwh = math.fsum(residual_import_series)

    location_emissions_kg = math.fsum(location_emissions_series)
    market_contracted_emissions_kg = math.fsum(market_contracted_series)
    market_residual_emissions_kg = math.fsum(market_residual_series)

    market_emissions_kg = market_contracted_emissions_kg + market_residual_emissions_kg
    total_consumption_kwh = total_grid_import_kwh + total_self_consumed_cfe_kwh
    total_matched_cfe_kwh = total_self_consumed_cfe_kwh + total_matched_gc_kwh

    location_weighted_intensity = (
        location_emissions_kg * 1000.0 / total_grid_import_kwh
        if total_grid_import_kwh > 0.0
        else 0.0
    )
    market_weighted_intensity = (
        market_emissions_kg * 1000.0 / total_grid_import_kwh
        if total_grid_import_kwh > 0.0
        else 0.0
    )
    location_consumption_intensity = (
        location_emissions_kg * 1000.0 / total_consumption_kwh
        if total_consumption_kwh > 0.0
        else 0.0
    )
    market_consumption_intensity = (
        market_emissions_kg * 1000.0 / total_consumption_kwh
        if total_consumption_kwh > 0.0
        else 0.0
    )

    reconciled_supply_kwh = total_matched_cfe_kwh + total_residual_import_kwh
    energy_balance_error_kwh = abs(reconciled_supply_kwh - total_consumption_kwh)
    scope2_reconciled = _is_reconciled(reconciled_supply_kwh, total_consumption_kwh)

    return {
        "methodology": "GHG Protocol Scope 2 Dual Reporting",
        "accounting_boundary": "scope2_attributional",
        "country": country,
        "used_default_grid_avg": data.get("grid_avg_factor_g_per_kwh") is None,
        "used_default_residual_mix": data.get("residual_mix_factor_g_per_kwh") is None,
        "intervals": horizon,
        "location_based": {
            "emissions_kg": location_emissions_kg,
            "emissions_t": location_emissions_kg / 1000.0,
            "weighted_intensity_g_per_kwh": location_weighted_intensity,
            "consumption_intensity_g_per_kwh": location_consumption_intensity,
            "grid_import_kwh": total_grid_import_kwh,
        },
        "market_based": {
            "emissions_kg": market_emissions_kg,
            "emissions_t": market_emissions_kg / 1000.0,
            "contracted_emissions_kg": market_contracted_emissions_kg,
            "residual_emissions_kg": market_residual_emissions_kg,
            "weighted_intensity_g_per_kwh": market_weighted_intensity,
            "consumption_intensity_g_per_kwh": market_consumption_intensity,
            "matched_contracted_gc_kwh": total_matched_gc_kwh,
            "excess_contracted_gc_kwh": total_excess_gc_kwh,
            "residual_import_kwh": total_residual_import_kwh,
        },
        "market_minus_location_kg": market_emissions_kg - location_emissions_kg,
        "energy_reconciliation": {
            "grid_import_kwh": total_grid_import_kwh,
            "self_consumed_cfe_kwh": total_self_consumed_cfe_kwh,
            "total_consumption_kwh": total_consumption_kwh,
            "contracted_gc_supplied_kwh": total_contracted_gc_supplied_kwh,
            "matched_contracted_gc_kwh": total_matched_gc_kwh,
            "matched_cfe_kwh": total_matched_cfe_kwh,
            "residual_import_kwh": total_residual_import_kwh,
            "energy_balance_error_kwh": energy_balance_error_kwh,
            "reconciled": scope2_reconciled,
        },
    }


# ---------------------------------------------------------------------------
# 2. EnergyTag 24/7 CFE Hourly / Interval Matching
# ---------------------------------------------------------------------------


def compute_247_cfe_matching(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute EnergyTag 24/7 Carbon-Free Energy interval matching metrics.

    Matches carbon-free energy generation (onsite CFE + time-stamped GCs)
    against demand interval-by-interval. Optionally incorporates a background
    ``grid_cfe_share`` (in ``[0.0, 1.0]``) on residual grid imports.

    When ``grid_cfe_share == 0.0``, it is a mathematical invariant that
    ``cfe_247_pct <= annual_volumetric_match_pct`` and ``temporal_gap_pct >= 0.0``.
    """
    data = _require_mapping(payload, "payload")
    if "demand_kwh" not in data:
        raise ValueError("demand_kwh is required")
    if "cfe_generation_kwh" not in data:
        raise ValueError("cfe_generation_kwh is required")

    demand = _as_float_series(data["demand_kwh"], "demand_kwh", min_value=0.0)
    horizon = len(demand)
    cfe_generation = _as_float_series(
        data["cfe_generation_kwh"],
        "cfe_generation_kwh",
        expected_length=horizon,
        min_value=0.0,
    )
    grid_cfe_share = _resolve_optional_series(
        data.get("grid_cfe_share"),
        horizon,
        0.0,
        "grid_cfe_share",
        min_value=0.0,
        max_value=1.0,
    )

    contractual_matched_series: list[float] = []
    grid_background_series: list[float] = []
    total_matched_series: list[float] = []
    surplus_series: list[float] = []
    uncovered_series: list[float] = []
    residual_fossil_series: list[float] = []

    fully_matched_intervals = 0
    partial_cfe_intervals = 0
    zero_cfe_intervals = 0
    zero_demand_intervals = 0

    for idx in range(horizon):
        d = demand[idx]
        g = cfe_generation[idx]
        share = grid_cfe_share[idx]

        matched_contractual = min(d, g)
        surplus = max(0.0, g - d)
        uncovered = max(0.0, d - g)
        bg_cfe = uncovered * share
        matched_total = matched_contractual + bg_cfe
        residual_fossil = uncovered - bg_cfe

        contractual_matched_series.append(matched_contractual)
        grid_background_series.append(bg_cfe)
        total_matched_series.append(matched_total)
        surplus_series.append(surplus)
        uncovered_series.append(uncovered)
        residual_fossil_series.append(residual_fossil)

        if d <= _EPS:
            zero_demand_intervals += 1
        elif matched_total >= d - _EPS:
            fully_matched_intervals += 1
        elif matched_total <= _EPS:
            zero_cfe_intervals += 1
        else:
            partial_cfe_intervals += 1

    total_demand_kwh = math.fsum(demand)
    total_cfe_generation_kwh = math.fsum(cfe_generation)
    contractual_matched_cfe_kwh = math.fsum(contractual_matched_series)
    grid_background_cfe_kwh = math.fsum(grid_background_series)
    total_matched_cfe_kwh = math.fsum(total_matched_series)
    surplus_cfe_kwh = math.fsum(surplus_series)
    uncovered_demand_kwh = math.fsum(uncovered_series)
    residual_fossil_import_kwh = math.fsum(residual_fossil_series)

    if total_demand_kwh > 0.0:
        cfe_247_pct = 100.0 * total_matched_cfe_kwh / total_demand_kwh
        contractual_cfe_247_pct = 100.0 * contractual_matched_cfe_kwh / total_demand_kwh
        annual_volumetric_match_pct = min(
            100.0, 100.0 * total_cfe_generation_kwh / total_demand_kwh
        )
    else:
        cfe_247_pct = 0.0
        contractual_cfe_247_pct = 0.0
        annual_volumetric_match_pct = 0.0

    raw_temporal_gap = annual_volumetric_match_pct - cfe_247_pct
    temporal_gap_pct = 0.0 if raw_temporal_gap < 0.0 else raw_temporal_gap

    raw_contractual_gap = annual_volumetric_match_pct - contractual_cfe_247_pct
    contractual_temporal_gap_pct = (
        0.0 if raw_contractual_gap < 0.0 else raw_contractual_gap
    )

    cfe_utilization_pct = (
        100.0 * contractual_matched_cfe_kwh / total_cfe_generation_kwh
        if total_cfe_generation_kwh > 0.0
        else 0.0
    )

    reconciled_demand_kwh = total_matched_cfe_kwh + residual_fossil_import_kwh
    reconciled_generation_kwh = contractual_matched_cfe_kwh + surplus_cfe_kwh
    demand_balance_error_kwh = abs(reconciled_demand_kwh - total_demand_kwh)
    generation_balance_error_kwh = abs(
        reconciled_generation_kwh - total_cfe_generation_kwh
    )
    cfe_reconciled = _is_reconciled(
        reconciled_demand_kwh, total_demand_kwh
    ) and _is_reconciled(reconciled_generation_kwh, total_cfe_generation_kwh)

    return {
        "methodology": "EnergyTag 24/7 CFE Granular Certificate Matching",
        "intervals": horizon,
        "total_demand_kwh": total_demand_kwh,
        "total_cfe_generation_kwh": total_cfe_generation_kwh,
        "matched_cfe_kwh": total_matched_cfe_kwh,
        "contractual_matched_cfe_kwh": contractual_matched_cfe_kwh,
        "grid_background_cfe_kwh": grid_background_cfe_kwh,
        "surplus_cfe_kwh": surplus_cfe_kwh,
        "uncovered_demand_kwh": uncovered_demand_kwh,
        "residual_fossil_import_kwh": residual_fossil_import_kwh,
        "cfe_247_pct": cfe_247_pct,
        "contractual_cfe_247_pct": contractual_cfe_247_pct,
        "annual_volumetric_match_pct": annual_volumetric_match_pct,
        "temporal_gap_pct": temporal_gap_pct,
        "contractual_temporal_gap_pct": contractual_temporal_gap_pct,
        "cfe_utilization_pct": cfe_utilization_pct,
        "fully_matched_intervals": fully_matched_intervals,
        "partial_cfe_intervals": partial_cfe_intervals,
        "zero_cfe_intervals": zero_cfe_intervals,
        "zero_demand_intervals": zero_demand_intervals,
        "energy_reconciliation": {
            "demand_balance_error_kwh": demand_balance_error_kwh,
            "generation_balance_error_kwh": generation_balance_error_kwh,
            "reconciled": cfe_reconciled,
        },
    }


# ---------------------------------------------------------------------------
# 3. Consequential Marginal Emissions (MEF) Flexibility Delta
# ---------------------------------------------------------------------------


def compute_marginal_emissions_delta(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute consequential Marginal Emission Factor (MEF) avoided emissions.

    Evaluates baseline vs controlled net grid import profiles (positive = import,
    negative = export) against time-varying or scalar marginal emission factors.
    Separates import-reduction savings from export-displacement credits.
    """
    data = _require_mapping(payload, "payload")
    if "baseline_net_import_kwh" not in data:
        raise ValueError("baseline_net_import_kwh is required")
    if "controlled_net_import_kwh" not in data:
        raise ValueError("controlled_net_import_kwh is required")

    baseline_net = _as_float_series(
        data["baseline_net_import_kwh"],
        "baseline_net_import_kwh",
    )
    horizon = len(baseline_net)
    controlled_net = _as_float_series(
        data["controlled_net_import_kwh"],
        "controlled_net_import_kwh",
        expected_length=horizon,
    )

    country, country_defaults = _resolve_country(data.get("country"))
    mef_series = _resolve_optional_series(
        data.get("marginal_factor_g_per_kwh"),
        horizon,
        float(country_defaults["marginal_g_per_kwh"]),
        "marginal_factor_g_per_kwh",
        min_value=0.0,
    )

    credit_exports = _as_bool(data.get("credit_exports", True), "credit_exports")
    if not credit_exports:
        export_factor_series = [0.0] * horizon
    elif data.get("export_credit_factor_g_per_kwh") is None:
        export_factor_series = mef_series
    else:
        export_factor_series = _resolve_optional_series(
            data["export_credit_factor_g_per_kwh"],
            horizon,
            0.0,
            "export_credit_factor_g_per_kwh",
            min_value=0.0,
        )

    baseline_import_series: list[float] = []
    baseline_export_series: list[float] = []
    controlled_import_series: list[float] = []
    controlled_export_series: list[float] = []

    baseline_import_emissions_series: list[float] = []
    baseline_export_credit_series: list[float] = []
    controlled_import_emissions_series: list[float] = []
    controlled_export_credit_series: list[float] = []

    for idx in range(horizon):
        b_net = baseline_net[idx]
        c_net = controlled_net[idx]
        mef = mef_series[idx]
        exp_mef = export_factor_series[idx]

        b_imp = max(0.0, b_net)
        b_exp = max(0.0, -b_net)
        c_imp = max(0.0, c_net)
        c_exp = max(0.0, -c_net)

        baseline_import_series.append(b_imp)
        baseline_export_series.append(b_exp)
        controlled_import_series.append(c_imp)
        controlled_export_series.append(c_exp)

        baseline_import_emissions_series.append(b_imp * mef / 1000.0)
        baseline_export_credit_series.append(b_exp * exp_mef / 1000.0)
        controlled_import_emissions_series.append(c_imp * mef / 1000.0)
        controlled_export_credit_series.append(c_exp * exp_mef / 1000.0)

    baseline_import_kwh = math.fsum(baseline_import_series)
    baseline_export_kwh = math.fsum(baseline_export_series)
    controlled_import_kwh = math.fsum(controlled_import_series)
    controlled_export_kwh = math.fsum(controlled_export_series)

    baseline_import_emissions_kg = math.fsum(baseline_import_emissions_series)
    baseline_export_credit_kg = math.fsum(baseline_export_credit_series)
    controlled_import_emissions_kg = math.fsum(controlled_import_emissions_series)
    controlled_export_credit_kg = math.fsum(controlled_export_credit_series)

    baseline_emissions_kg = baseline_import_emissions_kg - baseline_export_credit_kg
    controlled_emissions_kg = (
        controlled_import_emissions_kg - controlled_export_credit_kg
    )

    import_reduction_avoided_kg = (
        baseline_import_emissions_kg - controlled_import_emissions_kg
    )
    export_displacement_avoided_kg = (
        controlled_export_credit_kg - baseline_export_credit_kg
    )
    avoided_emissions_kg = baseline_emissions_kg - controlled_emissions_kg

    reduction_pct: float | None = (
        100.0 * avoided_emissions_kg / baseline_emissions_kg
        if baseline_emissions_kg > 0.0
        else None
    )

    recomposed_avoided_kg = import_reduction_avoided_kg + export_displacement_avoided_kg
    decomposition_error_kg = abs(recomposed_avoided_kg - avoided_emissions_kg)
    mef_scale_kg = max(
        baseline_import_emissions_kg,
        baseline_export_credit_kg,
        controlled_import_emissions_kg,
        controlled_export_credit_kg,
    )
    mef_reconciled = _is_reconciled(
        recomposed_avoided_kg,
        avoided_emissions_kg,
        scale=mef_scale_kg,
    )

    return {
        "methodology": "Consequential Marginal Emission Factor (MEF) Delta",
        "accounting_boundary": "consequential_mef",
        "country": country,
        "credit_exports": credit_exports,
        "used_default_mef": data.get("marginal_factor_g_per_kwh") is None,
        "intervals": horizon,
        "baseline_emissions_kg": baseline_emissions_kg,
        "baseline_emissions_t": baseline_emissions_kg / 1000.0,
        "baseline_import_emissions_kg": baseline_import_emissions_kg,
        "baseline_export_credit_kg": baseline_export_credit_kg,
        "controlled_emissions_kg": controlled_emissions_kg,
        "controlled_emissions_t": controlled_emissions_kg / 1000.0,
        "controlled_import_emissions_kg": controlled_import_emissions_kg,
        "controlled_export_credit_kg": controlled_export_credit_kg,
        "avoided_emissions_kg": avoided_emissions_kg,
        "avoided_emissions_t": avoided_emissions_kg / 1000.0,
        "import_reduction_avoided_kg": import_reduction_avoided_kg,
        "export_displacement_avoided_kg": export_displacement_avoided_kg,
        "reduction_pct": reduction_pct,
        "energy_summary": {
            "baseline_import_kwh": baseline_import_kwh,
            "baseline_export_kwh": baseline_export_kwh,
            "controlled_import_kwh": controlled_import_kwh,
            "controlled_export_kwh": controlled_export_kwh,
            "net_import_delta_kwh": (controlled_import_kwh - controlled_export_kwh)
            - (baseline_import_kwh - baseline_export_kwh),
        },
        "reconciliation": {
            "decomposition_error_kg": decomposition_error_kg,
            "reconciled": mef_reconciled,
        },
    }


# ---------------------------------------------------------------------------
# 4. Lifecycle Embodied Carbon Payback & Marginal Abatement Cost
# ---------------------------------------------------------------------------


def compute_lifecycle_carbon_payback(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute ISO 14040 / IEC 62933-5-2 embodied carbon payback and MAC.

    Amortizes upfront embodied emissions across each asset's service lifetime,
    computes net annual carbon benefit, carbon payback period (``None`` when
    operational avoided emissions <= 0), net lifetime savings, and marginal
    abatement cost in EUR/tCO2eq (``None`` when net annual carbon benefit <= 0
    or cost is omitted).
    """
    data = _require_mapping(payload, "payload")
    if "assets" not in data:
        raise ValueError("assets is required")
    if "annual_operational_avoided_kg" not in data:
        raise ValueError("annual_operational_avoided_kg is required")

    raw_assets = data["assets"]
    if isinstance(raw_assets, (str, bytes, bytearray)) or not isinstance(
        raw_assets, Sequence
    ):
        raise ValueError(
            f"assets must be a sequence of asset mappings, got {type(raw_assets).__name__}"
        )

    annual_operational_avoided_kg = _as_finite_float(
        data["annual_operational_avoided_kg"],
        "annual_operational_avoided_kg",
    )

    annualized_net_cost_eur: float | None = None
    if data.get("annualized_net_cost_eur") is not None:
        annualized_net_cost_eur = _as_finite_float(
            data["annualized_net_cost_eur"],
            "annualized_net_cost_eur",
        )

    asset_breakdown: list[dict[str, Any]] = []
    embodied_series: list[float] = []
    annualized_embodied_series: list[float] = []
    max_lifetime_years = 0.0

    for idx, raw_asset in enumerate(raw_assets):
        asset = _require_mapping(raw_asset, f"assets[{idx}]")
        raw_type = asset.get("type")
        if not isinstance(raw_type, str) or not raw_type.strip():
            raise ValueError(f"assets[{idx}].type must be a non-empty string")
        asset_type = raw_type.strip().lower()
        defaults = ASSET_EMBODIED_CARBON_DEFAULTS.get(asset_type)

        if "capacity_unit_value" not in asset:
            raise ValueError(f"assets[{idx}].capacity_unit_value is required")
        capacity_value = _as_finite_float(
            asset["capacity_unit_value"],
            f"assets[{idx}].capacity_unit_value",
            min_value=0.0,
        )

        used_default_factor = asset.get("embodied_kg_per_unit") is None
        if used_default_factor:
            if defaults is None:
                raise ValueError(
                    f"assets[{idx}].embodied_kg_per_unit is required for custom asset type {asset_type!r}"
                )
            embodied_per_unit = defaults["embodied_kg_per_unit"]
        else:
            embodied_per_unit = _as_finite_float(
                asset["embodied_kg_per_unit"],
                f"assets[{idx}].embodied_kg_per_unit",
                min_value=0.0,
            )

        used_default_lifetime = asset.get("lifetime_years") is None
        if used_default_lifetime:
            if defaults is None:
                raise ValueError(
                    f"assets[{idx}].lifetime_years is required for custom asset type {asset_type!r}"
                )
            lifetime_years = defaults["lifetime_years"]
        else:
            lifetime_years = _as_finite_float(
                asset["lifetime_years"],
                f"assets[{idx}].lifetime_years",
                strictly_positive=True,
            )

        embodied_kg = capacity_value * embodied_per_unit
        annual_embodied_kg = embodied_kg / lifetime_years

        embodied_series.append(embodied_kg)
        annualized_embodied_series.append(annual_embodied_kg)
        if lifetime_years > max_lifetime_years:
            max_lifetime_years = lifetime_years

        asset_breakdown.append(
            {
                "type": asset_type,
                "capacity_unit_value": capacity_value,
                "embodied_kg_per_unit": embodied_per_unit,
                "lifetime_years": lifetime_years,
                "embodied_kg": embodied_kg,
                "annualized_embodied_kg": annual_embodied_kg,
                "used_default_factor": used_default_factor,
                "used_default_lifetime": used_default_lifetime,
            }
        )

    total_embodied_kg = math.fsum(embodied_series)
    annualized_embodied_kg = math.fsum(annualized_embodied_series)

    if data.get("analysis_horizon_years") is not None:
        analysis_horizon_years = _as_finite_float(
            data["analysis_horizon_years"],
            "analysis_horizon_years",
            strictly_positive=True,
        )
    else:
        analysis_horizon_years = max_lifetime_years if max_lifetime_years > 0.0 else 1.0

    net_annual_carbon_benefit_kg = (
        annual_operational_avoided_kg - annualized_embodied_kg
    )
    net_lifetime_carbon_savings_kg = (
        net_annual_carbon_benefit_kg * analysis_horizon_years
    )

    carbon_payback_years: float | None = (
        total_embodied_kg / annual_operational_avoided_kg
        if annual_operational_avoided_kg > 0.0
        else None
    )

    marginal_abatement_cost_eur_per_tco2: float | None = (
        annualized_net_cost_eur / (net_annual_carbon_benefit_kg / 1000.0)
        if annualized_net_cost_eur is not None and net_annual_carbon_benefit_kg > 0.0
        else None
    )

    return {
        "methodology": "ISO 14040 / IEC 62933-5-2 Lifecycle Carbon Payback",
        "asset_count": len(asset_breakdown),
        "assets": asset_breakdown,
        "total_embodied_kg": total_embodied_kg,
        "total_embodied_t": total_embodied_kg / 1000.0,
        "annualized_embodied_kg": annualized_embodied_kg,
        "annual_operational_avoided_kg": annual_operational_avoided_kg,
        "net_annual_carbon_benefit_kg": net_annual_carbon_benefit_kg,
        "net_annual_carbon_benefit_t": net_annual_carbon_benefit_kg / 1000.0,
        "carbon_payback_years": carbon_payback_years,
        "analysis_horizon_years": analysis_horizon_years,
        "net_lifetime_carbon_savings_kg": net_lifetime_carbon_savings_kg,
        "net_lifetime_carbon_savings_t": net_lifetime_carbon_savings_kg / 1000.0,
        "annualized_net_cost_eur": annualized_net_cost_eur,
        "marginal_abatement_cost_eur_per_tco2": marginal_abatement_cost_eur_per_tco2,
    }


# ---------------------------------------------------------------------------
# 5. Unified Baseline-vs-Controlled Carbon Audit Orchestrator
# ---------------------------------------------------------------------------


def _extract_scenario_profiles(
    raw_scenario: Any,
    name: str,
    *,
    expected_length: int | None = None,
) -> dict[str, list[float]]:
    scenario = _require_mapping(raw_scenario, name)
    if "demand_kwh" not in scenario:
        raise ValueError(f"{name}.demand_kwh is required")
    if "grid_import_kwh" not in scenario:
        raise ValueError(f"{name}.grid_import_kwh is required")

    demand = _as_float_series(
        scenario["demand_kwh"],
        f"{name}.demand_kwh",
        expected_length=expected_length,
        min_value=0.0,
    )
    horizon = len(demand)

    grid_import = _as_float_series(
        scenario["grid_import_kwh"],
        f"{name}.grid_import_kwh",
        expected_length=horizon,
        min_value=0.0,
    )
    grid_export = (
        [0.0] * horizon
        if scenario.get("grid_export_kwh") is None
        else _as_float_series(
            scenario["grid_export_kwh"],
            f"{name}.grid_export_kwh",
            expected_length=horizon,
            min_value=0.0,
        )
    )
    self_consumed_cfe = (
        [0.0] * horizon
        if scenario.get("self_consumed_cfe_kwh") is None
        else _as_float_series(
            scenario["self_consumed_cfe_kwh"],
            f"{name}.self_consumed_cfe_kwh",
            expected_length=horizon,
            min_value=0.0,
        )
    )
    contracted_gc = (
        [0.0] * horizon
        if scenario.get("contracted_gc_kwh") is None
        else _as_float_series(
            scenario["contracted_gc_kwh"],
            f"{name}.contracted_gc_kwh",
            expected_length=horizon,
            min_value=0.0,
        )
    )

    if scenario.get("cfe_generation_kwh") is not None:
        cfe_generation = _as_float_series(
            scenario["cfe_generation_kwh"],
            f"{name}.cfe_generation_kwh",
            expected_length=horizon,
            min_value=0.0,
        )
    else:
        cfe_generation = [
            self_consumed_cfe[idx] + contracted_gc[idx] for idx in range(horizon)
        ]

    net_import = [grid_import[idx] - grid_export[idx] for idx in range(horizon)]

    return {
        "demand_kwh": demand,
        "grid_import_kwh": grid_import,
        "grid_export_kwh": grid_export,
        "self_consumed_cfe_kwh": self_consumed_cfe,
        "contracted_gc_kwh": contracted_gc,
        "cfe_generation_kwh": cfe_generation,
        "net_import_kwh": net_import,
    }


def evaluate_carbon_accounting(payload: dict[str, Any]) -> dict[str, Any]:
    """Run a unified baseline-vs-controlled carbon audit bundle.

    Combines GHG Protocol Scope 2 dual reporting, EnergyTag 24/7 CFE hourly/MTU
    matching (before and after flexibility), consequential MEF flexibility
    deltas, optional ISO 14040 / IEC 62933-5-2 lifecycle carbon payback, and
    exact energy/emissions reconciliation receipts.
    """
    data = _require_mapping(payload, "payload")
    if "baseline" not in data:
        raise ValueError("baseline is required")
    if "controlled" not in data:
        raise ValueError("controlled is required")

    country, _ = _resolve_country(data.get("country"))
    interval_minutes = _as_finite_float(
        data.get("interval_minutes", 60.0),
        "interval_minutes",
        strictly_positive=True,
    )

    baseline = _extract_scenario_profiles(data["baseline"], "baseline")
    horizon = len(baseline["demand_kwh"])
    controlled = _extract_scenario_profiles(
        data["controlled"],
        "controlled",
        expected_length=horizon,
    )
    horizon_hours = horizon * interval_minutes / 60.0

    shared_scope2_kwargs: dict[str, Any] = {
        "country": country,
        "grid_avg_factor_g_per_kwh": data.get("grid_avg_factor_g_per_kwh"),
        "residual_mix_factor_g_per_kwh": data.get("residual_mix_factor_g_per_kwh"),
        "contracted_factor_g_per_kwh": data.get("contracted_factor_g_per_kwh"),
    }

    baseline_scope2 = compute_scope2_dual_reporting(
        {
            **shared_scope2_kwargs,
            "grid_import_kwh": baseline["grid_import_kwh"],
            "self_consumed_cfe_kwh": baseline["self_consumed_cfe_kwh"],
            "contracted_gc_kwh": baseline["contracted_gc_kwh"],
        }
    )
    controlled_scope2 = compute_scope2_dual_reporting(
        {
            **shared_scope2_kwargs,
            "grid_import_kwh": controlled["grid_import_kwh"],
            "self_consumed_cfe_kwh": controlled["self_consumed_cfe_kwh"],
            "contracted_gc_kwh": controlled["contracted_gc_kwh"],
        }
    )

    baseline_cfe = compute_247_cfe_matching(
        {
            "demand_kwh": baseline["demand_kwh"],
            "cfe_generation_kwh": baseline["cfe_generation_kwh"],
            "grid_cfe_share": data.get("grid_cfe_share"),
        }
    )
    controlled_cfe = compute_247_cfe_matching(
        {
            "demand_kwh": controlled["demand_kwh"],
            "cfe_generation_kwh": controlled["cfe_generation_kwh"],
            "grid_cfe_share": data.get("grid_cfe_share"),
        }
    )

    mef_delta = compute_marginal_emissions_delta(
        {
            "country": country,
            "baseline_net_import_kwh": baseline["net_import_kwh"],
            "controlled_net_import_kwh": controlled["net_import_kwh"],
            "marginal_factor_g_per_kwh": data.get("marginal_factor_g_per_kwh"),
            "export_credit_factor_g_per_kwh": data.get(
                "export_credit_factor_g_per_kwh"
            ),
            "credit_exports": data.get("credit_exports", True),
        }
    )

    lifecycle_payback: dict[str, Any] | None = None
    if data.get("assets") is not None:
        if data.get("annualization_factor") is not None:
            annualization_factor = _as_finite_float(
                data["annualization_factor"],
                "annualization_factor",
                strictly_positive=True,
            )
        else:
            annualization_factor = 8760.0 / horizon_hours

        if data.get("annual_operational_avoided_kg") is not None:
            annual_avoided_kg = _as_finite_float(
                data["annual_operational_avoided_kg"],
                "annual_operational_avoided_kg",
            )
        else:
            annual_avoided_kg = (
                float(mef_delta["avoided_emissions_kg"]) * annualization_factor
            )

        lifecycle_payback = compute_lifecycle_carbon_payback(
            {
                "assets": data["assets"],
                "annual_operational_avoided_kg": annual_avoided_kg,
                "annualized_net_cost_eur": data.get("annualized_net_cost_eur"),
                "analysis_horizon_years": data.get("analysis_horizon_years"),
            }
        )
        lifecycle_payback["annualization_factor"] = annualization_factor

    b_s2_err = float(
        baseline_scope2["energy_reconciliation"]["energy_balance_error_kwh"]
    )
    c_s2_err = float(
        controlled_scope2["energy_reconciliation"]["energy_balance_error_kwh"]
    )
    b_cfe_err = max(
        float(baseline_cfe["energy_reconciliation"]["demand_balance_error_kwh"]),
        float(baseline_cfe["energy_reconciliation"]["generation_balance_error_kwh"]),
    )
    c_cfe_err = max(
        float(controlled_cfe["energy_reconciliation"]["demand_balance_error_kwh"]),
        float(controlled_cfe["energy_reconciliation"]["generation_balance_error_kwh"]),
    )
    mef_err = float(mef_delta["reconciliation"]["decomposition_error_kg"])

    all_reconciled = (
        bool(baseline_scope2["energy_reconciliation"]["reconciled"])
        and bool(controlled_scope2["energy_reconciliation"]["reconciled"])
        and bool(baseline_cfe["energy_reconciliation"]["reconciled"])
        and bool(controlled_cfe["energy_reconciliation"]["reconciled"])
        and bool(mef_delta["reconciliation"]["reconciled"])
    )

    return {
        "country": country,
        "intervals": horizon,
        "interval_minutes": interval_minutes,
        "horizon_hours": horizon_hours,
        "scope2_dual_reporting": {
            "baseline": baseline_scope2,
            "controlled": controlled_scope2,
            "location_based_avoided_kg": (
                float(baseline_scope2["location_based"]["emissions_kg"])
                - float(controlled_scope2["location_based"]["emissions_kg"])
            ),
            "market_based_avoided_kg": (
                float(baseline_scope2["market_based"]["emissions_kg"])
                - float(controlled_scope2["market_based"]["emissions_kg"])
            ),
        },
        "cfe_247_matching": {
            "baseline": baseline_cfe,
            "controlled": controlled_cfe,
            "cfe_247_uplift_pct_points": (
                float(controlled_cfe["cfe_247_pct"])
                - float(baseline_cfe["cfe_247_pct"])
            ),
            "temporal_gap_reduction_pct_points": (
                float(baseline_cfe["temporal_gap_pct"])
                - float(controlled_cfe["temporal_gap_pct"])
            ),
            "additional_matched_cfe_kwh": (
                float(controlled_cfe["matched_cfe_kwh"])
                - float(baseline_cfe["matched_cfe_kwh"])
            ),
        },
        "consequential_mef": mef_delta,
        "lifecycle_payback": lifecycle_payback,
        "reconciliation": {
            "baseline_scope2_energy_error_kwh": b_s2_err,
            "controlled_scope2_energy_error_kwh": c_s2_err,
            "baseline_cfe_energy_error_kwh": b_cfe_err,
            "controlled_cfe_energy_error_kwh": c_cfe_err,
            "mef_decomposition_error_kg": mef_err,
            "all_balances_reconciled": all_reconciled,
            "separation_notice": (
                "Location-based Scope 2, Market-based Scope 2, and Consequential MEF "
                "metrics represent distinct accounting boundaries and must not be summed."
            ),
        },
    }
