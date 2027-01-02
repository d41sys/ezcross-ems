"""2D PV x BESS capacity sweep with sensitivity grid and baseline delta analysis.

Pure calculation module (Python stdlib only; no DB, ORM, FastAPI, Pydantic, or I/O).
All public entrypoints are deterministic ``dict`` in / ``dict`` out functions with
strict finite-value, non-boolean, and physical-domain validation.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

from app.services.calculations.costs import calc_npv
from app.services.calculations.sensitivity import sensitivity_analysis

_EPS: Final[float] = 1e-12
_MAX_AXIS_POINTS: Final[int] = 25
_MAX_GRID_CELLS: Final[int] = 400
_HOURS_PER_YEAR: Final[float] = 8760.0

_DEFAULT_IMPORT_TARIFF_EUR_PER_KWH: Final[float] = 0.28
_DEFAULT_EXPORT_TARIFF_EUR_PER_KWH: Final[float] = 0.07
_DEFAULT_DEMAND_CHARGE_EUR_PER_KW_YEAR: Final[float] = 0.0
_DEFAULT_DT_HOURS: Final[float] = 1.0
_DEFAULT_PV_CAPEX_EUR_PER_KWP: Final[float] = 1100.0
_DEFAULT_BESS_CAPEX_EUR_PER_KWH: Final[float] = 380.0
_DEFAULT_PV_OPEX_PCT: Final[float] = 0.015
_DEFAULT_BESS_OPEX_PCT: Final[float] = 0.02
_DEFAULT_BESS_C_RATE: Final[float] = 0.5
_DEFAULT_ETA_CHARGE: Final[float] = 0.95
_DEFAULT_ETA_DISCHARGE: Final[float] = 0.95
_DEFAULT_SOC_MIN: Final[float] = 0.1
_DEFAULT_SOC_MAX: Final[float] = 0.9
_DEFAULT_SOC_INIT: Final[float] = 0.5
_DEFAULT_DISCOUNT_RATE: Final[float] = 0.06
_DEFAULT_LIFETIME_YEARS: Final[int] = 20


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _require_mapping(value: Any, name: str = "payload") -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _require_finite_float(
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
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and result <= 0.0:
        raise ValueError(f"{name} must be > 0, got {result}")
    if min_value is not None and result < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {result}")
    if max_value is not None and result > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {result}")
    return _normalize_zero(result)


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _require_float_series(
    value: Any,
    name: str,
    *,
    expected_length: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(
            f"{name} must be a sequence of finite numbers, got {type(value).__name__}"
        )
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_length is not None and len(value) != expected_length:
        raise ValueError(
            f"{name} length ({len(value)}) must match expected length ({expected_length})"
        )
    return [
        _require_finite_float(
            item,
            f"{name}[{idx}]",
            min_value=min_value,
            max_value=max_value,
        )
        for idx, item in enumerate(value)
    ]


def _resolve_tariff_series(
    raw: Any,
    length: int,
    default_scalar: float,
    name: str,
) -> list[float]:
    if raw is None:
        return [default_scalar] * length
    if not isinstance(raw, bool) and isinstance(raw, (int, float)):
        scalar = _require_finite_float(raw, name, min_value=0.0)
        return [scalar] * length
    return _require_float_series(raw, name, expected_length=length, min_value=0.0)


def _resolve_axis(
    data: Mapping[str, Any],
    *,
    list_key: str,
    min_key: str,
    max_key: str,
    steps_key: str,
    default_values: tuple[float, ...],
) -> list[float]:
    raw_list = data.get(list_key)
    if raw_list is not None:
        values = _require_float_series(raw_list, list_key, min_value=0.0)
        unique_sorted = sorted(set(values))
        if len(unique_sorted) > _MAX_AXIS_POINTS:
            raise ValueError(
                f"{list_key} cannot exceed {_MAX_AXIS_POINTS} unique points "
                f"(got {len(unique_sorted)})"
            )
        return unique_sorted

    has_min = data.get(min_key) is not None
    has_max = data.get(max_key) is not None
    if has_min or has_max:
        if not (has_min and has_max):
            raise ValueError(f"Both {min_key} and {max_key} must be provided together")
        lo = _require_finite_float(data[min_key], min_key, min_value=0.0)
        hi = _require_finite_float(data[max_key], max_key, min_value=0.0)
        if lo > hi:
            raise ValueError(f"{min_key} ({lo}) must be <= {max_key} ({hi})")
        steps = _require_int(
            data.get(steps_key, 5),
            steps_key,
            min_value=1,
            max_value=_MAX_AXIS_POINTS,
        )
        if steps == 1 or math.isclose(lo, hi, abs_tol=_EPS):
            return [lo]
        delta = (hi - lo) / float(steps - 1)
        return [_normalize_zero(round(lo + idx * delta, 6)) for idx in range(steps)]

    return list(default_values)


def _capital_recovery_factor(discount_rate: float, lifetime_years: int) -> float:
    if discount_rate <= _EPS:
        return 1.0 / float(lifetime_years)
    factor = (1.0 + discount_rate) ** lifetime_years
    return (discount_rate * factor) / (factor - 1.0)


def _repeating_start_kwh(
    *,
    net_kw: Sequence[float],
    p_max_kw: float,
    e_min: float,
    e_max: float,
    e_init: float,
    eta_charge: float,
    eta_discharge: float,
    dt_hours: float,
) -> float:
    """The energy to start with so that the battery ends with as much.

    The result is scaled to a year, and so would energy be that was there at the start and
    is gone at the end. A step adds or takes an amount that does not depend on the energy in
    the battery, up to a limit. So do all steps together: start + shift, kept in low..high.
    """
    shift, low, high = 0.0, e_min, e_max
    for net in net_kw:
        power = min(abs(net), p_max_kw) * dt_hours
        step = -power / eta_discharge if net > 0.0 else power * eta_charge
        shift += step
        low = max(e_min, min(e_max, low + step))
        high = max(e_min, min(e_max, high + step))
    if abs(shift) <= _EPS:
        return max(low, min(high, e_init))
    return high if shift > 0.0 else low


def _evaluate_cell(
    *,
    pv_kwp: float,
    bess_kwh: float,
    load_kw: Sequence[float],
    pv_unit: Sequence[float],
    import_tariff: Sequence[float],
    export_tariff: Sequence[float],
    demand_charge_eur_per_kw_year: float,
    dt_hours: float,
    annualization_factor: float,
    pv_capex_eur_per_kwp: float,
    bess_capex_eur_per_kwh: float,
    pv_opex_pct_capex: float,
    bess_opex_pct_capex: float,
    bess_c_rate: float,
    eta_charge: float,
    eta_discharge: float,
    soc_min: float,
    soc_max: float,
    soc_init: float,
    crf: float,
    discount_rate: float,
    lifetime_years: int,
    baseline_annual_energy_cost_eur: float | None = None,
    baseline_annualized_total_cost_eur: float | None = None,
) -> dict[str, Any]:
    """Simulate greedy self-consumption dispatch for one (PV kWp, BESS kWh) pair."""
    n_steps = len(load_kw)
    e_min = bess_kwh * soc_min
    e_max = bess_kwh * soc_max
    p_max = bess_kwh * bess_c_rate
    e_soc = _repeating_start_kwh(
        net_kw=[load - pv_kwp * pv for load, pv in zip(load_kw, pv_unit, strict=True)],
        p_max_kw=p_max,
        e_min=e_min,
        e_max=e_max,
        e_init=bess_kwh * soc_init,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        dt_hours=dt_hours,
    )

    import_kwh_terms: list[float] = []
    export_kwh_terms: list[float] = []
    pv_kwh_terms: list[float] = []
    load_kwh_terms: list[float] = []
    energy_cost_terms: list[float] = []
    bess_throughput_terms: list[float] = []
    peak_import_kw = 0.0

    for t in range(n_steps):
        load_t = load_kw[t]
        pv_t = pv_kwp * pv_unit[t]
        net_t = load_t - pv_t

        import_t = 0.0
        export_t = 0.0

        if net_t < 0.0:
            surplus_kw = -net_t
            if bess_kwh > 0.0 and p_max > 0.0:
                headroom_kwh = max(0.0, e_max - e_soc)
                max_ch_kw = min(
                    surplus_kw, p_max, headroom_kwh / (dt_hours * eta_charge)
                )
                stored_kwh = max_ch_kw * dt_hours * eta_charge
                e_soc = min(e_max, e_soc + stored_kwh)
                bess_throughput_terms.append(0.5 * stored_kwh)
                export_t = max(0.0, surplus_kw - max_ch_kw)
            else:
                export_t = surplus_kw
        elif net_t > 0.0:
            deficit_kw = net_t
            if bess_kwh > 0.0 and p_max > 0.0:
                avail_kwh = max(0.0, e_soc - e_min)
                max_dis_kw = min(
                    deficit_kw, p_max, (avail_kwh * eta_discharge) / dt_hours
                )
                drawn_kwh = (max_dis_kw * dt_hours) / eta_discharge
                e_soc = max(e_min, e_soc - drawn_kwh)
                bess_throughput_terms.append(0.5 * drawn_kwh)
                import_t = max(0.0, deficit_kw - max_dis_kw)
            else:
                import_t = deficit_kw

        if import_t > peak_import_kw:
            peak_import_kw = import_t

        imp_kwh = import_t * dt_hours
        exp_kwh = export_t * dt_hours
        import_kwh_terms.append(imp_kwh)
        export_kwh_terms.append(exp_kwh)
        pv_kwh_terms.append(pv_t * dt_hours)
        load_kwh_terms.append(load_t * dt_hours)
        energy_cost_terms.append(
            imp_kwh * import_tariff[t] - exp_kwh * export_tariff[t]
        )

    horizon_import_kwh = math.fsum(import_kwh_terms)
    horizon_export_kwh = math.fsum(export_kwh_terms)
    horizon_pv_kwh = math.fsum(pv_kwh_terms)
    horizon_load_kwh = math.fsum(load_kwh_terms)
    horizon_energy_cost_eur = math.fsum(energy_cost_terms)
    horizon_bess_throughput_kwh = math.fsum(bess_throughput_terms)

    annual_import_kwh = horizon_import_kwh * annualization_factor
    annual_export_kwh = horizon_export_kwh * annualization_factor
    annual_pv_kwh = horizon_pv_kwh * annualization_factor
    annual_load_kwh = horizon_load_kwh * annualization_factor
    annual_demand_charge_eur = peak_import_kw * demand_charge_eur_per_kw_year
    annual_energy_cost_eur = (
        horizon_energy_cost_eur * annualization_factor + annual_demand_charge_eur
    )

    if annual_load_kwh > _EPS:
        self_sufficiency_pct = max(
            0.0, min(100.0, 100.0 * (1.0 - annual_import_kwh / annual_load_kwh))
        )
    else:
        self_sufficiency_pct = 0.0

    if annual_pv_kwh > _EPS:
        self_consumption_pct = max(
            0.0, min(100.0, 100.0 * (1.0 - annual_export_kwh / annual_pv_kwh))
        )
    else:
        self_consumption_pct = 0.0

    pv_capex = pv_kwp * pv_capex_eur_per_kwp
    bess_capex = bess_kwh * bess_capex_eur_per_kwh
    capex_eur = pv_capex + bess_capex
    annual_opex_eur = pv_capex * pv_opex_pct_capex + bess_capex * bess_opex_pct_capex
    annualized_capex_eur = capex_eur * crf
    annualized_total_cost_eur = (
        annualized_capex_eur + annual_opex_eur + annual_energy_cost_eur
    )

    base_energy = (
        annual_energy_cost_eur
        if baseline_annual_energy_cost_eur is None
        else baseline_annual_energy_cost_eur
    )
    base_total = (
        annualized_total_cost_eur
        if baseline_annualized_total_cost_eur is None
        else baseline_annualized_total_cost_eur
    )

    annual_energy_savings_eur = base_energy - annual_energy_cost_eur
    annual_net_savings_eur = annual_energy_savings_eur - annual_opex_eur
    annualized_cost_savings_eur = base_total - annualized_total_cost_eur

    payback_years: float | None
    if capex_eur <= _EPS:
        payback_years = 0.0
    elif annual_net_savings_eur > _EPS:
        payback_years = capex_eur / annual_net_savings_eur
    else:
        payback_years = None

    npv_eur = calc_npv(
        capex_eur,
        annual_energy_savings_eur,
        annual_opex_eur,
        discount_rate,
        lifetime_years,
    )

    return {
        "pv_kwp": _normalize_zero(pv_kwp),
        "bess_kwh": _normalize_zero(bess_kwh),
        "capex_eur": _normalize_zero(capex_eur),
        "annual_opex_eur": _normalize_zero(annual_opex_eur),
        "annual_energy_cost_eur": _normalize_zero(annual_energy_cost_eur),
        "annualized_total_cost_eur": _normalize_zero(annualized_total_cost_eur),
        "annual_energy_savings_eur": _normalize_zero(annual_energy_savings_eur),
        "annual_net_savings_eur": _normalize_zero(annual_net_savings_eur),
        "annualized_cost_savings_eur": _normalize_zero(annualized_cost_savings_eur),
        "payback_years": (
            _normalize_zero(payback_years) if payback_years is not None else None
        ),
        "npv_eur": _normalize_zero(npv_eur),
        "self_sufficiency_pct": _normalize_zero(self_sufficiency_pct),
        "self_consumption_pct": _normalize_zero(self_consumption_pct),
        "peak_import_kw": _normalize_zero(peak_import_kw),
        "annual_import_kwh": _normalize_zero(annual_import_kwh),
        "annual_export_kwh": _normalize_zero(annual_export_kwh),
        "annual_pv_kwh": _normalize_zero(annual_pv_kwh),
        "annual_bess_throughput_kwh": _normalize_zero(
            horizon_bess_throughput_kwh * annualization_factor
        ),
    }


def compute_capacity_sweep_grid(payload: dict[str, Any]) -> dict[str, Any]:
    """Sweep a 2D PV (kWp) x BESS (kWh) capacity grid and compute sensitivity metrics.

    Args:
        payload: Dict with ``load_kw``, ``pv_unit_profile_kw_per_kwp``, optional
            ``pv_capacities_kwp`` (or ``pv_min_kwp``/``pv_max_kwp``/``pv_steps``),
            optional ``bess_capacities_kwh`` (or ``bess_min_kwh``/``bess_max_kwh``/
            ``bess_steps``), tariff series/scalars, BESS parameters, and financial
            parameters.

    Returns:
        Dict containing axis coordinates, flat ``grid`` cells, 2D matrices for
        total cost, payback, self-sufficiency, peak import, and NPV, the
        ``baseline`` (0 kWp PV / 0 kWh BESS) reference, the ``optimal`` sizing
        point, ``baseline_delta``, and ``tornado_sensitivity`` around the optimum.
    """
    data = _require_mapping(payload, "payload")
    if "load_kw" not in data:
        raise ValueError("load_kw is required")
    if "pv_unit_profile_kw_per_kwp" not in data:
        raise ValueError("pv_unit_profile_kw_per_kwp is required")

    load_kw = _require_float_series(data["load_kw"], "load_kw", min_value=0.0)
    horizon = len(load_kw)
    pv_unit = _require_float_series(
        data["pv_unit_profile_kw_per_kwp"],
        "pv_unit_profile_kw_per_kwp",
        expected_length=horizon,
        min_value=0.0,
    )

    dt_hours = _require_finite_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        strictly_positive=True,
    )
    import_tariff = _resolve_tariff_series(
        data.get("import_tariff_eur_per_kwh"),
        horizon,
        _DEFAULT_IMPORT_TARIFF_EUR_PER_KWH,
        "import_tariff_eur_per_kwh",
    )
    export_tariff = _resolve_tariff_series(
        data.get("export_tariff_eur_per_kwh"),
        horizon,
        _DEFAULT_EXPORT_TARIFF_EUR_PER_KWH,
        "export_tariff_eur_per_kwh",
    )
    demand_charge = _require_finite_float(
        data.get(
            "demand_charge_eur_per_kw_year",
            _DEFAULT_DEMAND_CHARGE_EUR_PER_KW_YEAR,
        ),
        "demand_charge_eur_per_kw_year",
        min_value=0.0,
    )

    pv_capex = _require_finite_float(
        data.get("pv_capex_eur_per_kwp", _DEFAULT_PV_CAPEX_EUR_PER_KWP),
        "pv_capex_eur_per_kwp",
        min_value=0.0,
    )
    bess_capex = _require_finite_float(
        data.get("bess_capex_eur_per_kwh", _DEFAULT_BESS_CAPEX_EUR_PER_KWH),
        "bess_capex_eur_per_kwh",
        min_value=0.0,
    )
    pv_opex_pct = _require_finite_float(
        data.get("pv_opex_pct_capex", _DEFAULT_PV_OPEX_PCT),
        "pv_opex_pct_capex",
        min_value=0.0,
        max_value=1.0,
    )
    bess_opex_pct = _require_finite_float(
        data.get("bess_opex_pct_capex", _DEFAULT_BESS_OPEX_PCT),
        "bess_opex_pct_capex",
        min_value=0.0,
        max_value=1.0,
    )
    bess_c_rate = _require_finite_float(
        data.get("bess_c_rate", _DEFAULT_BESS_C_RATE),
        "bess_c_rate",
        strictly_positive=True,
    )
    eta_charge = _require_finite_float(
        data.get("bess_eta_charge", _DEFAULT_ETA_CHARGE),
        "bess_eta_charge",
        strictly_positive=True,
        max_value=1.0,
    )
    eta_discharge = _require_finite_float(
        data.get("bess_eta_discharge", _DEFAULT_ETA_DISCHARGE),
        "bess_eta_discharge",
        strictly_positive=True,
        max_value=1.0,
    )
    soc_min = _require_finite_float(
        data.get("bess_soc_min", _DEFAULT_SOC_MIN),
        "bess_soc_min",
        min_value=0.0,
        max_value=1.0,
    )
    soc_max = _require_finite_float(
        data.get("bess_soc_max", _DEFAULT_SOC_MAX),
        "bess_soc_max",
        min_value=0.0,
        max_value=1.0,
    )
    if soc_min > soc_max:
        raise ValueError(
            f"bess_soc_min ({soc_min}) must be <= bess_soc_max ({soc_max})"
        )
    soc_init = _require_finite_float(
        data.get("bess_soc_init", _DEFAULT_SOC_INIT),
        "bess_soc_init",
        min_value=soc_min,
        max_value=soc_max,
    )
    discount_rate = _require_finite_float(
        data.get("discount_rate", _DEFAULT_DISCOUNT_RATE),
        "discount_rate",
        min_value=0.0,
        max_value=1.0,
    )
    lifetime_years = _require_int(
        data.get("lifetime_years", _DEFAULT_LIFETIME_YEARS),
        "lifetime_years",
        min_value=1,
        max_value=100,
    )

    pv_axis = _resolve_axis(
        data,
        list_key="pv_capacities_kwp",
        min_key="pv_min_kwp",
        max_key="pv_max_kwp",
        steps_key="pv_steps",
        default_values=(0.0, 25.0, 50.0, 75.0, 100.0),
    )
    bess_axis = _resolve_axis(
        data,
        list_key="bess_capacities_kwh",
        min_key="bess_min_kwh",
        max_key="bess_max_kwh",
        steps_key="bess_steps",
        default_values=(0.0, 25.0, 50.0, 100.0, 150.0),
    )
    total_cells = len(pv_axis) * len(bess_axis)
    if total_cells > _MAX_GRID_CELLS:
        raise ValueError(
            f"Capacity sweep grid size ({total_cells}) exceeds maximum {_MAX_GRID_CELLS}"
        )

    horizon_hours = float(horizon) * dt_hours
    annualization_factor = _HOURS_PER_YEAR / horizon_hours
    crf = _capital_recovery_factor(discount_rate, lifetime_years)

    shared_kwargs: dict[str, Any] = {
        "load_kw": load_kw,
        "pv_unit": pv_unit,
        "import_tariff": import_tariff,
        "export_tariff": export_tariff,
        "demand_charge_eur_per_kw_year": demand_charge,
        "dt_hours": dt_hours,
        "annualization_factor": annualization_factor,
        "pv_capex_eur_per_kwp": pv_capex,
        "bess_capex_eur_per_kwh": bess_capex,
        "pv_opex_pct_capex": pv_opex_pct,
        "bess_opex_pct_capex": bess_opex_pct,
        "bess_c_rate": bess_c_rate,
        "eta_charge": eta_charge,
        "eta_discharge": eta_discharge,
        "soc_min": soc_min,
        "soc_max": soc_max,
        "soc_init": soc_init,
        "crf": crf,
        "discount_rate": discount_rate,
        "lifetime_years": lifetime_years,
    }

    baseline = _evaluate_cell(pv_kwp=0.0, bess_kwh=0.0, **shared_kwargs)
    base_energy_cost = float(baseline["annual_energy_cost_eur"])
    base_total_cost = float(baseline["annualized_total_cost_eur"])

    grid_cells: list[dict[str, Any]] = []
    cost_matrix: list[list[float]] = []
    payback_matrix: list[list[float | None]] = []
    ss_matrix: list[list[float]] = []
    peak_matrix: list[list[float]] = []
    npv_matrix: list[list[float]] = []

    best_cell: dict[str, Any] | None = None
    best_indices: tuple[int, int] = (0, 0)

    for pv_idx, pv_kwp in enumerate(pv_axis):
        cost_row: list[float] = []
        payback_row: list[float | None] = []
        ss_row: list[float] = []
        peak_row: list[float] = []
        npv_row: list[float] = []

        for bess_idx, bess_kwh in enumerate(bess_axis):
            cell = _evaluate_cell(
                pv_kwp=pv_kwp,
                bess_kwh=bess_kwh,
                baseline_annual_energy_cost_eur=base_energy_cost,
                baseline_annualized_total_cost_eur=base_total_cost,
                **shared_kwargs,
            )
            cell["pv_index"] = pv_idx
            cell["bess_index"] = bess_idx
            grid_cells.append(cell)

            cost_row.append(float(cell["annualized_total_cost_eur"]))
            payback_row.append(cell["payback_years"])
            ss_row.append(float(cell["self_sufficiency_pct"]))
            peak_row.append(float(cell["peak_import_kw"]))
            npv_row.append(float(cell["npv_eur"]))

            if best_cell is None or (
                cell["annualized_total_cost_eur"],
                cell["capex_eur"],
                cell["pv_kwp"],
                cell["bess_kwh"],
            ) < (
                best_cell["annualized_total_cost_eur"],
                best_cell["capex_eur"],
                best_cell["pv_kwp"],
                best_cell["bess_kwh"],
            ):
                best_cell = cell
                best_indices = (pv_idx, bess_idx)

        cost_matrix.append(cost_row)
        payback_matrix.append(payback_row)
        ss_matrix.append(ss_row)
        peak_matrix.append(peak_row)
        npv_matrix.append(npv_row)

    assert best_cell is not None

    tornado = sensitivity_analysis(
        base_capex=float(best_cell["capex_eur"]),
        base_annual_revenue=float(best_cell["annual_energy_savings_eur"]),
        base_annual_opex=float(best_cell["annual_opex_eur"]),
        discount_rate=discount_rate,
        lifetime_years=lifetime_years,
    )

    baseline_delta = {
        "annualized_cost_savings_eur": _normalize_zero(
            base_total_cost - float(best_cell["annualized_total_cost_eur"])
        ),
        "annualized_cost_reduction_pct": _normalize_zero(
            100.0
            * (base_total_cost - float(best_cell["annualized_total_cost_eur"]))
            / base_total_cost
            if base_total_cost > _EPS
            else 0.0
        ),
        "annual_energy_cost_savings_eur": _normalize_zero(
            base_energy_cost - float(best_cell["annual_energy_cost_eur"])
        ),
        "peak_import_reduction_kw": _normalize_zero(
            float(baseline["peak_import_kw"]) - float(best_cell["peak_import_kw"])
        ),
        "self_sufficiency_gain_pct_points": _normalize_zero(
            float(best_cell["self_sufficiency_pct"])
            - float(baseline["self_sufficiency_pct"])
        ),
        "npv_eur": float(best_cell["npv_eur"]),
        "payback_years": best_cell["payback_years"],
    }

    return {
        "methodology": "2D PV x BESS Capacity Sweep with Financial Sensitivity Grid",
        "horizon_steps": horizon,
        "dt_hours": dt_hours,
        "annualization_factor": annualization_factor,
        "pv_capacities_kwp": pv_axis,
        "bess_capacities_kwh": bess_axis,
        "grid_shape": {"pv_count": len(pv_axis), "bess_count": len(bess_axis)},
        "baseline": baseline,
        "optimal": {
            **best_cell,
            "pv_index": best_indices[0],
            "bess_index": best_indices[1],
        },
        "baseline_delta": baseline_delta,
        "matrices": {
            "annualized_total_cost_eur": cost_matrix,
            "payback_years": payback_matrix,
            "self_sufficiency_pct": ss_matrix,
            "peak_import_kw": peak_matrix,
            "npv_eur": npv_matrix,
        },
        "grid": grid_cells,
        "tornado_sensitivity": tornado,
    }
