"""Full KPI suite for DigiRES — Phase D.1–D.4.

Pure calculation module (no DB access, no side effects).
All functions are deterministic: dict in / dict out.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# Grid emission factors (kgCO2/kWh) — EU average + country-specific
_EMISSION_FACTORS: dict[str, float] = {
    "NL": 0.389,
    "SE": 0.013,
    "BE": 0.167,
    "EU": 0.295,
}

_FALLBACK_EMISSION_FACTOR: float = 0.295  # EU average
_DIRECT_NPV_LOOP_LIMIT: int = 10_000


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _round2(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"KPI value overflowed to non-finite float ({value!r})")
    return _normalize_zero(round(value, 2))


def _round4(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"KPI value overflowed to non-finite float ({value!r})")
    return _normalize_zero(round(value, 4))


def _validate_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} exceeds finite float range") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if min_value is not None and out < min_value:
        raise ValueError(f"{name} must be >= {min_value} (got {out})")
    return _normalize_zero(out)


def _validate_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a positive integer")
    if value <= 0:
        raise ValueError(f"{name} must be > 0 (got {value})")
    try:
        float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} exceeds finite float range") from exc
    return value


def _validate_float_sequence(
    values: Any,
    name: str,
    *,
    min_value: float | None = None,
) -> list[float]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    return [
        _validate_finite_float(v, f"{name}[{idx}]", min_value=min_value)
        for idx, v in enumerate(values)
    ]


def _validate_dispatch(dispatch: Any) -> list[dict[str, float | None]]:
    if isinstance(dispatch, (str, bytes)) or not isinstance(dispatch, Sequence):
        raise ValueError("dispatch must be a sequence of hourly dispatch mappings")
    cleaned: list[dict[str, float | None]] = []
    for idx, entry in enumerate(dispatch):
        if not isinstance(entry, Mapping):
            raise ValueError(f"dispatch[{idx}] must be a mapping")
        row: dict[str, float | None] = {}
        for field in (
            "grid_import_kw",
            "grid_export_kw",
            "battery_charge_kw",
            "battery_discharge_kw",
        ):
            raw = entry.get(field, 0.0)
            row[field] = _validate_finite_float(
                raw, f"dispatch[{idx}]['{field}']", min_value=0.0
            )
        raw_soc = entry.get("battery_soc", None)
        row["battery_soc"] = (
            None
            if raw_soc is None
            else _validate_finite_float(
                raw_soc, f"dispatch[{idx}]['battery_soc']", min_value=0.0
            )
        )
        cleaned.append(row)
    return cleaned


def _resolve_npv_horizon(config: Mapping[str, Any] | None) -> int:
    if config is None:
        return 10
    if not isinstance(config, Mapping):
        raise ValueError("config must be a mapping or None")
    raw_kpi_cfg = config.get("kpi")
    if raw_kpi_cfg is None:
        return 10
    if not isinstance(raw_kpi_cfg, Mapping):
        raise ValueError("config['kpi'] must be a mapping")
    return _validate_positive_int(
        raw_kpi_cfg.get("npv_horizon_years", 10), "config.kpi.npv_horizon_years"
    )


def _safe_fsum(values: Iterable[float], name: str) -> float:
    try:
        total = math.fsum(values)
    except OverflowError as exc:
        raise ValueError(f"{name} overflowed during summation") from exc
    return _normalize_zero(total)


def _safe_mul(left: float, right: float, name: str) -> float:
    product = left * right
    if not math.isfinite(product):
        raise ValueError(f"{name} overflowed during multiplication")
    return _normalize_zero(product)


def _safe_div(numerator: float, denominator: float, name: str) -> float:
    if denominator == 0.0:
        raise ValueError(f"{name} encountered zero denominator")
    quotient = numerator / denominator
    if not math.isfinite(quotient):
        raise ValueError(f"{name} overflowed during division")
    return _normalize_zero(quotient)


def _emission_factor(country: str) -> float:
    """Return grid emission factor for the given country code (kgCO2/kWh)."""
    code = _validate_non_empty_str(country, "country").upper()
    return _EMISSION_FACTORS.get(code, _FALLBACK_EMISSION_FACTOR)


# ---------------------------------------------------------------------------
# D.1  Energy KPIs
# ---------------------------------------------------------------------------


def _compute_energy_kpis(
    dispatch: Sequence[Mapping[str, float | None]],
    demand_forecast: Sequence[float],
    pv_forecast_p50: Sequence[float],
) -> tuple[dict[str, Any], float]:
    """Compute energy balance KPIs from validated hourly dispatch dicts."""
    n = len(dispatch)
    grid_imports = [float(d["grid_import_kw"] or 0.0) for d in dispatch]
    grid_exports = [float(d["grid_export_kw"] or 0.0) for d in dispatch]
    bat_charges = [float(d["battery_charge_kw"] or 0.0) for d in dispatch]
    bat_discharges = [float(d["battery_discharge_kw"] or 0.0) for d in dispatch]

    grid_import_kwh = _safe_fsum(grid_imports, "grid_import_kwh")
    grid_export_kwh = _safe_fsum(grid_exports, "grid_export_kwh")
    peak_import_kw = max(grid_imports, default=0.0)

    total_demand = _safe_fsum(demand_forecast[:n], "total_demand")

    # Self-sufficiency: fraction of demand NOT covered by grid
    self_sufficiency_pct = (
        _round2(
            max(
                0.0,
                min(
                    100.0,
                    (1.0 - _safe_div(grid_import_kwh, total_demand, "self_sufficiency"))
                    * 100.0,
                ),
            )
        )
        if total_demand > 0.0
        else 0.0
    )

    # Self-consumption: fraction of PV actually used on-site (not exported)
    total_pv = _safe_fsum(pv_forecast_p50[:n], "total_pv")
    pv_used = max(0.0, total_pv - grid_export_kwh)
    self_consumption_pct = (
        _round2(
            max(
                0.0,
                min(
                    100.0,
                    _safe_div(pv_used, total_pv, "self_consumption") * 100.0,
                ),
            )
        )
        if total_pv > 0.0
        else 0.0
    )

    # Battery cycles (if battery data present)
    battery_cycles: float | None = None
    total_charge_kwh = _safe_fsum(bat_charges, "total_charge_kwh")
    last_soc = dispatch[-1]["battery_soc"] if dispatch else None
    any_battery_active = any(
        c > 0.0 or dc > 0.0 for c, dc in zip(bat_charges, bat_discharges, strict=True)
    )
    if any_battery_active and last_soc is not None and last_soc > 0.0:
        max_soc = max((d["battery_soc"] or 0.0 for d in dispatch), default=0.0)
        if max_soc > 0.0:
            battery_cycles = _round2(
                _safe_div(total_charge_kwh, max_soc, "battery_cycles")
            )

    return (
        {
            "self_sufficiency_pct": self_sufficiency_pct,
            "self_consumption_pct": self_consumption_pct,
            "grid_import_kwh": _round2(grid_import_kwh),
            "grid_export_kwh": _round2(grid_export_kwh),
            "peak_import_kw": _round2(peak_import_kw),
            "battery_cycles": battery_cycles,
        },
        grid_import_kwh,
    )


# ---------------------------------------------------------------------------
# D.2  Economic KPIs
# ---------------------------------------------------------------------------


def _compute_economic_kpis(
    dispatch: Sequence[Mapping[str, float | None]],
    demand_forecast: Sequence[float],
    tariffs_import: Sequence[float],
    tariffs_export: Sequence[float],
    capex_eur: float,
    discount_rate: float,
    grid_import_kwh: float,
    npv_horizon_years: int = 10,
) -> dict[str, Any]:
    """Compute cost, payback, NPV, and LCOE KPIs."""
    _ = grid_import_kwh
    n = len(dispatch)

    # Actual cost: sum(import * import_price - export * export_price)
    cost_terms: list[float] = []
    for h, d in enumerate(dispatch):
        imp_price = tariffs_import[h] if h < len(tariffs_import) else 0.0
        exp_price = tariffs_export[h] if h < len(tariffs_export) else 0.0
        imp_kw = float(d["grid_import_kw"] or 0.0)
        exp_kw = float(d["grid_export_kw"] or 0.0)
        cost_terms.append(_safe_mul(imp_kw, imp_price, "hourly_import_cost"))
        cost_terms.append(-_safe_mul(exp_kw, exp_price, "hourly_export_revenue"))
    total_cost_eur = _safe_fsum(cost_terms, "total_cost_eur")

    # Baseline cost: all demand from grid at import price (no PV, no battery)
    baseline_terms = [
        _safe_mul(
            demand_forecast[h],
            tariffs_import[h] if h < len(tariffs_import) else 0.0,
            "hourly_baseline_cost",
        )
        for h in range(min(n, len(demand_forecast)))
    ]
    baseline_cost_eur = _safe_fsum(baseline_terms, "baseline_cost_eur")

    savings_eur = baseline_cost_eur - total_cost_eur
    if not math.isfinite(savings_eur):
        raise ValueError("savings_eur overflowed to non-finite float")

    grid_savings_eur_pct = (
        _round2(
            _safe_mul(
                _safe_div(savings_eur, baseline_cost_eur, "grid_savings_eur_pct"),
                100.0,
                "grid_savings_eur_pct",
            )
        )
        if baseline_cost_eur > 0.0
        else 0.0
    )

    # Annualise horizon savings to yearly (8760h)
    annual_savings = _safe_mul(savings_eur, 8760.0 / max(1, n), "annual_savings")

    # Simple payback (years)
    simple_payback_years: float | None = None
    if savings_eur > 0.0 and annual_savings > 0.0:
        simple_payback_years = _round2(
            _safe_div(capex_eur, annual_savings, "simple_payback_years")
        )

    # NPV over npv_horizon_years (annualised)
    if discount_rate == 0.0:
        undiscounted = _safe_mul(
            annual_savings, float(npv_horizon_years), "npv_undiscounted"
        )
        npv_eur = _round2(_safe_fsum((-capex_eur, undiscounted), "npv_eur"))
    elif npv_horizon_years <= _DIRECT_NPV_LOOP_LIMIT:
        npv_terms: list[float] = [-capex_eur]
        for year in range(1, npv_horizon_years + 1):
            try:
                discount_factor = (1.0 + discount_rate) ** year
            except OverflowError:
                break
            npv_terms.append(annual_savings / discount_factor)
        npv_eur = _round2(_safe_fsum(npv_terms, "npv_eur"))
    else:
        horizon_f = float(npv_horizon_years)
        exponent = horizon_f * math.log1p(discount_rate)
        numerator = 1.0 if not math.isfinite(exponent) else -math.expm1(-exponent)
        pv_factor = min(horizon_f, _safe_div(numerator, discount_rate, "npv_pv_factor"))
        pv_savings = _safe_mul(annual_savings, pv_factor, "npv_pv_savings")
        npv_eur = _round2(_safe_fsum((-capex_eur, pv_savings), "npv_eur"))

    # LCOE: total_cost / total_demand
    total_demand = _safe_fsum(demand_forecast[:n], "total_demand")
    lcoe_eur_kwh = (
        _round4(_safe_div(total_cost_eur, total_demand, "lcoe_eur_kwh"))
        if total_demand > 0.0
        else 0.0
    )

    return {
        "total_cost_eur": _round2(total_cost_eur),
        "grid_savings_eur_pct": grid_savings_eur_pct,
        "simple_payback_years": simple_payback_years,
        "npv_eur": npv_eur,
        "lcoe_eur_kwh": lcoe_eur_kwh,
    }


# ---------------------------------------------------------------------------
# D.3  Environmental KPIs
# ---------------------------------------------------------------------------


def _compute_environmental_kpis(
    grid_import_kwh: float,
    demand_forecast: Sequence[float],
    dispatch_len: int,
    country: str,
    tariffs_import: Sequence[float],
) -> dict[str, Any]:
    """Compute CO2 and renewable share KPIs."""
    _ = tariffs_import
    ef = _emission_factor(country)
    co2_emissions_raw = _safe_mul(grid_import_kwh, ef, "co2_emissions_kg")
    co2_emissions_kg = _round2(co2_emissions_raw)

    # Baseline: all demand from grid
    total_demand = _safe_fsum(demand_forecast[:dispatch_len], "total_demand")
    baseline_co2_raw = _safe_mul(total_demand, ef, "baseline_co2_kg")
    co2_savings_kg = _round2(baseline_co2_raw - co2_emissions_raw)

    renewable_share_pct = (
        _round2(
            max(
                0.0,
                min(
                    100.0,
                    (1.0 - _safe_div(grid_import_kwh, total_demand, "renewable_share"))
                    * 100.0,
                ),
            )
        )
        if total_demand > 0.0
        else 0.0
    )

    return {
        "co2_emissions_kg": co2_emissions_kg,
        "co2_savings_kg": co2_savings_kg,
        "renewable_share_pct": renewable_share_pct,
    }


# ---------------------------------------------------------------------------
# D.4  Operational KPIs
# ---------------------------------------------------------------------------


def _compute_operational_kpis(
    dispatch: Sequence[Mapping[str, float | None]],
    algorithm: str,
    solve_time_s: float,
    forecast_mape_pct: float | None,
) -> dict[str, Any]:
    """Compute algorithm / operational KPIs."""
    end_of_day_soc_pct: float | None = None
    if dispatch:
        last_soc = dispatch[-1]["battery_soc"]
        if last_soc is not None and last_soc > 0.0:
            max_soc = max((d["battery_soc"] or 0.0 for d in dispatch), default=0.0)
            if max_soc > 0.0:
                end_of_day_soc_pct = _round2(
                    _safe_div(last_soc, max_soc, "end_of_day_soc_pct") * 100.0
                )

    return {
        "algorithm": algorithm,
        "solve_time_s": _round2(solve_time_s),
        "forecast_mape_pct": (
            _round2(forecast_mape_pct) if forecast_mape_pct is not None else None
        ),
        "end_of_day_soc_pct": end_of_day_soc_pct,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def compute_full_kpi_suite(
    dispatch: Sequence[Mapping[str, Any]],
    pv_forecast_p50: Sequence[float],
    demand_forecast: Sequence[float],
    tariffs_import: Sequence[float],
    tariffs_export: Sequence[float],
    capex_eur: float,
    discount_rate: float,
    project_lifetime_years: int,
    country: str,
    algorithm: str,
    solve_time_s: float,
    forecast_mape_pct: float | None,
    config: CalculationConfig | Mapping[str, Any] | None = None,
    transformer_capacity_kw: float | None = None,
) -> dict[str, Any]:
    """Compute the full KPI suite from hourly dispatch data.

    This is a pure function -- no DB access, no side effects.

    Args:
        dispatch: Sequence of HourlyDispatch-compatible mappings from an
            optimization solution.
        pv_forecast_p50: Hourly PV generation (P50) in kWh.
        demand_forecast: Hourly total electricity demand in kWh.
        tariffs_import: Hourly import electricity tariff in EUR/kWh.
        tariffs_export: Hourly export electricity tariff in EUR/kWh.
        capex_eur: Capital expenditure of the system in EUR (>= 0).
        discount_rate: Annual discount rate (e.g. 0.05 for 5%, >= 0).
        project_lifetime_years: Positive integer lifetime for economic analysis.
        country: ISO-2 country code for emission factor lookup (e.g. "NL").
        algorithm: Name of the optimization algorithm used.
        solve_time_s: Wall-clock solve time in seconds (>= 0).
        forecast_mape_pct: Mean absolute percentage error of the PV forecast,
            or None if unavailable.
        config: Optional calculation configuration mapping.
        transformer_capacity_kw: Optional transformer capacity in kW (>= 0).

    Returns:
        Flat dict with all KPI keys. All float values are finite and rounded
        to 2 decimals (LCOE to 4).
    """
    validated_dispatch = _validate_dispatch(dispatch)
    validated_pv = _validate_float_sequence(
        pv_forecast_p50, "pv_forecast_p50", min_value=0.0
    )
    validated_demand = _validate_float_sequence(
        demand_forecast, "demand_forecast", min_value=0.0
    )
    validated_tariffs_import = _validate_float_sequence(
        tariffs_import, "tariffs_import"
    )
    validated_tariffs_export = _validate_float_sequence(
        tariffs_export, "tariffs_export"
    )
    validated_capex = _validate_finite_float(capex_eur, "capex_eur", min_value=0.0)
    validated_discount = _validate_finite_float(
        discount_rate, "discount_rate", min_value=0.0
    )
    _validate_positive_int(project_lifetime_years, "project_lifetime_years")
    validated_country = _validate_non_empty_str(country, "country")
    validated_algorithm = _validate_non_empty_str(algorithm, "algorithm")
    validated_solve_time = _validate_finite_float(
        solve_time_s, "solve_time_s", min_value=0.0
    )
    validated_mape = (
        None
        if forecast_mape_pct is None
        else _validate_finite_float(
            forecast_mape_pct, "forecast_mape_pct", min_value=0.0
        )
    )
    if transformer_capacity_kw is not None:
        _validate_finite_float(
            transformer_capacity_kw, "transformer_capacity_kw", min_value=0.0
        )
    npv_horizon = _resolve_npv_horizon(config)

    if not validated_dispatch:
        return {
            "self_sufficiency_pct": 0.0,
            "self_consumption_pct": 0.0,
            "grid_import_kwh": 0.0,
            "grid_export_kwh": 0.0,
            "peak_import_kw": 0.0,
            "battery_cycles": None,
            "total_cost_eur": 0.0,
            "grid_savings_eur_pct": 0.0,
            "simple_payback_years": None,
            "npv_eur": _round2(-validated_capex),
            "lcoe_eur_kwh": 0.0,
            "co2_emissions_kg": 0.0,
            "co2_savings_kg": 0.0,
            "renewable_share_pct": 0.0,
            "algorithm": validated_algorithm,
            "solve_time_s": _round2(validated_solve_time),
            "forecast_mape_pct": (
                _round2(validated_mape) if validated_mape is not None else None
            ),
            "end_of_day_soc_pct": None,
        }

    energy, exact_grid_import_kwh = _compute_energy_kpis(
        validated_dispatch, validated_demand, validated_pv
    )

    economic = _compute_economic_kpis(
        dispatch=validated_dispatch,
        demand_forecast=validated_demand,
        tariffs_import=validated_tariffs_import,
        tariffs_export=validated_tariffs_export,
        capex_eur=validated_capex,
        discount_rate=validated_discount,
        grid_import_kwh=exact_grid_import_kwh,
        npv_horizon_years=npv_horizon,
    )

    environmental = _compute_environmental_kpis(
        grid_import_kwh=exact_grid_import_kwh,
        demand_forecast=validated_demand,
        dispatch_len=len(validated_dispatch),
        country=validated_country,
        tariffs_import=validated_tariffs_import,
    )

    operational = _compute_operational_kpis(
        dispatch=validated_dispatch,
        algorithm=validated_algorithm,
        solve_time_s=validated_solve_time,
        forecast_mape_pct=validated_mape,
    )

    return {**energy, **economic, **environmental, **operational}
