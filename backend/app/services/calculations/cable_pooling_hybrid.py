"""NL/EU cable pooling hybrid PV + wind + DC/AC-coupled BESS curtailment recovery engine.

Pure calculation module (stdlib-only, no DB access, no I/O, deterministic dict in /
dict out). Models co-located Solar PV, Wind, and DC- or AC-coupled BESS sharing a
single firm or dynamic non-firm grid connection (e.g., Dutch Energiewet / TenneT / DSO
ATR85 congestion profiles and IEC 62933-2-1 energy-storage accounting).

All multi-step accumulations use ``math.fsum`` and all conservation checks use
magnitude-scaled tolerances ``max(1e-12, 1e-9 * abs(scale))``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

# ---------------------------------------------------------------------------
# Module-level default constants
# ---------------------------------------------------------------------------
_DEFAULT_STEP_HOURS: float = 1.0
_DEFAULT_ETA_INVERTER: float = 0.97
_DEFAULT_ETA_CHARGE: float = 0.95
_DEFAULT_ETA_DISCHARGE: float = 0.95
_DEFAULT_ETA_DC_DC: float = 1.0
_DEFAULT_SOC_MIN: float = 0.1
_DEFAULT_SOC_MAX: float = 0.9
_MAX_VALUE_SEGMENTS: int = 48
_TERMINAL_PENALTY: float = 1e12

CouplingMode = Literal["dc", "ac"]


# ---------------------------------------------------------------------------
# Tolerance and strict input validation helpers
# ---------------------------------------------------------------------------
def _tol(scale: float) -> float:
    """Return magnitude-scaled numerical tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


def _validate_bool(value: Any, name: str) -> bool:
    """Validate that ``value`` is strictly a Python ``bool``."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean, got {type(value).__name__}")
    return value


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    """Validate a finite numeric scalar, rejecting booleans, NaN, and Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and num <= 0.0:
        raise ValueError(f"{name} must be > 0, got {num}")
    if min_value is not None and num < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {num}")
    if max_value is not None and num > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {num}")
    return num


def _validate_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    allow_negative: bool = False,
) -> list[float]:
    """Validate a non-empty 1-D numeric sequence."""
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Sequence
    ):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    n = len(value)
    if n == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and n != expected_len:
        raise ValueError(
            f"{name} length ({n}) does not match horizon length ({expected_len})"
        )
    out: list[float] = []
    min_val = None if allow_negative else 0.0
    for idx, item in enumerate(value):
        out.append(_validate_finite_float(item, f"{name}[{idx}]", min_value=min_val))
    return out


def _validate_scalar_or_series(
    value: Any,
    name: str,
    expected_len: int,
    *,
    allow_negative: bool = False,
) -> list[float]:
    """Validate a scalar (broadcast to ``expected_len``) or a length-matched series."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        min_val = None if allow_negative else 0.0
        scalar = _validate_finite_float(value, name, min_value=min_val)
        return [scalar] * expected_len
    return _validate_series(
        value, name, expected_len=expected_len, allow_negative=allow_negative
    )


# ---------------------------------------------------------------------------
# Internal data structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _ValidatedInputs:
    n_steps: int
    step_hours: float
    pv_dc_kw: list[float]
    wind_ac_kw: list[float]
    site_load_kw: list[float]
    pv_inverter_ac_max_kw: float
    eta_inverter: float
    eta_inverter_rectifier: float
    grid_export_limit_kw: list[float]
    grid_import_limit_kw: list[float]
    export_price_eur_per_kwh: list[float]
    import_price_eur_per_kwh: list[float]
    bess_coupling: CouplingMode
    bess_energy_kwh: float
    bess_charge_power_kw: float
    bess_discharge_power_kw: float
    soc_min: float
    soc_max: float
    soc_init: float
    eta_charge: float
    eta_discharge: float
    eta_dc_dc: float
    degradation_cost_eur_per_kwh: float
    demand_charge_eur_per_kw: float
    export_demand_charge_eur_per_kw: float
    grid_expansion_capex_eur_per_kw: float
    pv_installed_kwp: float
    wind_installed_kw: float
    allow_grid_charging: bool
    allow_dc_bess_ac_charge: bool
    allow_economic_curtailment: bool
    enforce_terminal_soc: bool


@dataclass(frozen=True)
class _BaselineResult:
    pv_dc_used_kw: list[float]
    pv_dc_to_inverter_kw: list[float]
    pv_ac_to_bus_kw: list[float]
    pv_ac_avail_kw: list[float]
    wind_ac_used_kw: list[float]
    grid_export_kw: list[float]
    grid_import_kw: list[float]
    curtailed_inverter_kw: list[float]
    curtailed_grid_kw: list[float]
    curtailed_negative_price_kw: list[float]
    pv_dc_curtailed_kw: list[float]
    wind_ac_curtailed_kw: list[float]
    export_revenue_eur: float
    import_cost_eur: float
    demand_charge_eur: float
    net_revenue_eur: float
    peak_import_kw: float
    peak_export_kw: float
    total_curtailed_ac_equiv_mwh: float
    grid_export_mwh: float


@dataclass(frozen=True)
class _StepTiers:
    # PAVA-monotone (soc_kwh_cap, cost_or_val_eur_per_soc_kwh) for backward DP
    charge_tiers: list[tuple[float, float]]
    discharge_tiers: list[tuple[float, float]]
    # Physical sequential (soc_kwh_cap, cost_or_val_eur_per_soc_kwh) for forward step
    raw_charge_tiers: list[tuple[float, float]]
    raw_discharge_tiers: list[tuple[float, float]]
    max_charge_soc_kwh: float
    max_discharge_soc_kwh: float
    allow_ac_to_dc_step: bool


@dataclass(frozen=True)
class _DispatchResult:
    pv_dc_used_kw: list[float]
    pv_dc_to_inverter_kw: list[float]
    pv_dc_to_bess_kw: list[float]
    pv_dc_clipped_recovered_kw: list[float]
    pv_ac_to_bus_kw: list[float]
    wind_ac_used_kw: list[float]
    bess_dc_charge_kw: list[float]
    bess_dc_discharge_kw: list[float]
    bess_ac_charge_kw: list[float]
    bess_ac_discharge_kw: list[float]
    bess_soc_kwh: list[float]
    bess_soc_pct: list[float]
    grid_export_kw: list[float]
    grid_import_kw: list[float]
    curtailed_inverter_kw: list[float]
    curtailed_grid_kw: list[float]
    curtailed_negative_price_kw: list[float]
    pv_dc_curtailed_kw: list[float]
    wind_ac_curtailed_kw: list[float]
    inverter_dc_input_kw: list[float]
    step_net_revenue_eur: list[float]
    bess_internal_charged_kwh: list[float]
    bess_internal_discharged_kwh: list[float]
    export_revenue_eur: float
    import_cost_eur: float
    demand_charge_eur: float
    degradation_cost_eur: float
    net_revenue_eur: float
    peak_import_kw: float
    peak_export_kw: float


# ---------------------------------------------------------------------------
# Input parsing
# ---------------------------------------------------------------------------
def _parse_and_validate_inputs(params: Mapping[str, Any]) -> _ValidatedInputs:
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping/dict")

    has_pv = "pv_dc_kw" in params and params["pv_dc_kw"] is not None
    has_wind = "wind_ac_kw" in params and params["wind_ac_kw"] is not None
    if not has_pv and not has_wind:
        raise ValueError("At least one of pv_dc_kw or wind_ac_kw must be provided")

    if has_pv:
        pv_dc_kw = _validate_series(params["pv_dc_kw"], "pv_dc_kw")
        n_steps = len(pv_dc_kw)
        wind_ac_kw = (
            _validate_series(params["wind_ac_kw"], "wind_ac_kw", expected_len=n_steps)
            if has_wind
            else [0.0] * n_steps
        )
    else:
        wind_ac_kw = _validate_series(params["wind_ac_kw"], "wind_ac_kw")
        n_steps = len(wind_ac_kw)
        pv_dc_kw = [0.0] * n_steps

    step_hours = _validate_finite_float(
        params.get("step_hours", _DEFAULT_STEP_HOURS),
        "step_hours",
        strictly_positive=True,
    )
    eta_inverter = _validate_finite_float(
        params.get("eta_inverter", _DEFAULT_ETA_INVERTER),
        "eta_inverter",
        strictly_positive=True,
        max_value=1.0,
    )
    eta_inverter_rectifier = _validate_finite_float(
        params.get("eta_inverter_rectifier", eta_inverter),
        "eta_inverter_rectifier",
        strictly_positive=True,
        max_value=1.0,
    )

    max_pv_dc = max(pv_dc_kw)
    max_wind_ac = max(wind_ac_kw)

    if (
        "pv_inverter_ac_max_kw" in params
        and params["pv_inverter_ac_max_kw"] is not None
    ):
        pv_inverter_ac_max_kw = _validate_finite_float(
            params["pv_inverter_ac_max_kw"], "pv_inverter_ac_max_kw", min_value=0.0
        )
    else:
        pv_inverter_ac_max_kw = max_pv_dc * eta_inverter

    if "site_load_kw" in params and params["site_load_kw"] is not None:
        site_load_kw = _validate_series(
            params["site_load_kw"], "site_load_kw", expected_len=n_steps
        )
    else:
        site_load_kw = [0.0] * n_steps

    if "grid_export_limit_kw" not in params or params["grid_export_limit_kw"] is None:
        raise ValueError("grid_export_limit_kw is required")
    grid_export_limit_kw = _validate_scalar_or_series(
        params["grid_export_limit_kw"], "grid_export_limit_kw", n_steps
    )

    if "grid_import_limit_kw" in params and params["grid_import_limit_kw"] is not None:
        grid_import_limit_kw = _validate_scalar_or_series(
            params["grid_import_limit_kw"], "grid_import_limit_kw", n_steps
        )
    else:
        grid_import_limit_kw = list(grid_export_limit_kw)

    if (
        "export_price_eur_per_kwh" not in params
        or params["export_price_eur_per_kwh"] is None
    ):
        raise ValueError("export_price_eur_per_kwh is required")
    export_price_eur_per_kwh = _validate_scalar_or_series(
        params["export_price_eur_per_kwh"],
        "export_price_eur_per_kwh",
        n_steps,
        allow_negative=True,
    )

    if (
        "import_price_eur_per_kwh" in params
        and params["import_price_eur_per_kwh"] is not None
    ):
        import_price_eur_per_kwh = _validate_scalar_or_series(
            params["import_price_eur_per_kwh"],
            "import_price_eur_per_kwh",
            n_steps,
            allow_negative=True,
        )
    else:
        import_price_eur_per_kwh = list(export_price_eur_per_kwh)

    coupling_raw = params.get("bess_coupling", "ac")
    if coupling_raw not in ("dc", "ac"):
        raise ValueError(f"bess_coupling must be 'dc' or 'ac', got {coupling_raw!r}")
    bess_coupling: CouplingMode = coupling_raw

    bess_energy_kwh = _validate_finite_float(
        params.get("bess_energy_kwh", 0.0), "bess_energy_kwh", min_value=0.0
    )
    bess_power_kw = _validate_finite_float(
        params.get("bess_power_kw", 0.0), "bess_power_kw", min_value=0.0
    )
    bess_charge_power_kw = _validate_finite_float(
        params.get("bess_charge_power_kw", bess_power_kw),
        "bess_charge_power_kw",
        min_value=0.0,
    )
    bess_discharge_power_kw = _validate_finite_float(
        params.get("bess_discharge_power_kw", bess_power_kw),
        "bess_discharge_power_kw",
        min_value=0.0,
    )

    soc_min = _validate_finite_float(
        params.get("soc_min", _DEFAULT_SOC_MIN),
        "soc_min",
        min_value=0.0,
        max_value=1.0,
    )
    soc_max = _validate_finite_float(
        params.get("soc_max", _DEFAULT_SOC_MAX),
        "soc_max",
        min_value=0.0,
        max_value=1.0,
    )
    if soc_min > soc_max:
        raise ValueError(f"soc_min ({soc_min}) must be <= soc_max ({soc_max})")

    if "soc_init" in params and params["soc_init"] is not None:
        soc_init = _validate_finite_float(
            params["soc_init"], "soc_init", min_value=0.0, max_value=1.0
        )
        if soc_init < soc_min or soc_init > soc_max:
            raise ValueError(
                f"soc_init ({soc_init}) must lie within [soc_min, soc_max] "
                f"([{soc_min}, {soc_max}])"
            )
    else:
        soc_init = soc_min

    eta_charge = _validate_finite_float(
        params.get("eta_charge", _DEFAULT_ETA_CHARGE),
        "eta_charge",
        strictly_positive=True,
        max_value=1.0,
    )
    eta_discharge = _validate_finite_float(
        params.get("eta_discharge", _DEFAULT_ETA_DISCHARGE),
        "eta_discharge",
        strictly_positive=True,
        max_value=1.0,
    )
    eta_dc_dc = _validate_finite_float(
        params.get("eta_dc_dc", _DEFAULT_ETA_DC_DC),
        "eta_dc_dc",
        strictly_positive=True,
        max_value=1.0,
    )

    degradation_cost_eur_per_kwh = _validate_finite_float(
        params.get("degradation_cost_eur_per_kwh", 0.0),
        "degradation_cost_eur_per_kwh",
        min_value=0.0,
    )
    demand_charge_eur_per_kw = _validate_finite_float(
        params.get("demand_charge_eur_per_kw", 0.0),
        "demand_charge_eur_per_kw",
        min_value=0.0,
    )
    export_demand_charge_eur_per_kw = _validate_finite_float(
        params.get("export_demand_charge_eur_per_kw", 0.0),
        "export_demand_charge_eur_per_kw",
        min_value=0.0,
    )
    grid_expansion_capex_eur_per_kw = _validate_finite_float(
        params.get("grid_expansion_capex_eur_per_kw", 0.0),
        "grid_expansion_capex_eur_per_kw",
        min_value=0.0,
    )

    pv_installed_kwp = _validate_finite_float(
        params.get("pv_installed_kwp", max_pv_dc),
        "pv_installed_kwp",
        min_value=0.0,
    )
    wind_installed_kw = _validate_finite_float(
        params.get("wind_installed_kw", max_wind_ac),
        "wind_installed_kw",
        min_value=0.0,
    )

    allow_grid_charging = _validate_bool(
        params.get("allow_grid_charging", True), "allow_grid_charging"
    )
    allow_dc_bess_ac_charge = _validate_bool(
        params.get("allow_dc_bess_ac_charge", True), "allow_dc_bess_ac_charge"
    )
    allow_economic_curtailment = _validate_bool(
        params.get("allow_economic_curtailment", True), "allow_economic_curtailment"
    )
    enforce_terminal_soc = _validate_bool(
        params.get("enforce_terminal_soc", False), "enforce_terminal_soc"
    )

    return _ValidatedInputs(
        n_steps=n_steps,
        step_hours=step_hours,
        pv_dc_kw=pv_dc_kw,
        wind_ac_kw=wind_ac_kw,
        site_load_kw=site_load_kw,
        pv_inverter_ac_max_kw=pv_inverter_ac_max_kw,
        eta_inverter=eta_inverter,
        eta_inverter_rectifier=eta_inverter_rectifier,
        grid_export_limit_kw=grid_export_limit_kw,
        grid_import_limit_kw=grid_import_limit_kw,
        export_price_eur_per_kwh=export_price_eur_per_kwh,
        import_price_eur_per_kwh=import_price_eur_per_kwh,
        bess_coupling=bess_coupling,
        bess_energy_kwh=bess_energy_kwh,
        bess_charge_power_kw=bess_charge_power_kw,
        bess_discharge_power_kw=bess_discharge_power_kw,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_init=soc_init,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        eta_dc_dc=eta_dc_dc,
        degradation_cost_eur_per_kwh=degradation_cost_eur_per_kwh,
        demand_charge_eur_per_kw=demand_charge_eur_per_kw,
        export_demand_charge_eur_per_kw=export_demand_charge_eur_per_kw,
        grid_expansion_capex_eur_per_kw=grid_expansion_capex_eur_per_kw,
        pv_installed_kwp=pv_installed_kwp,
        wind_installed_kw=wind_installed_kw,
        allow_grid_charging=allow_grid_charging,
        allow_dc_bess_ac_charge=allow_dc_bess_ac_charge,
        allow_economic_curtailment=allow_economic_curtailment,
        enforce_terminal_soc=enforce_terminal_soc,
    )


# ---------------------------------------------------------------------------
# Baseline (no-BESS) and PV-only evaluators
# ---------------------------------------------------------------------------
def _split_ac_curtailment(
    pv_ac_avail: float,
    wind_ac: float,
    curt_grid: float,
    curt_neg: float,
) -> tuple[float, float, float, float]:
    """Proportionally attribute AC-bus curtailment between PV AC and Wind AC."""
    re_ac = pv_ac_avail + wind_ac
    if re_ac <= 0.0 or (curt_grid <= 0.0 and curt_neg <= 0.0):
        return 0.0, 0.0, 0.0, 0.0
    pv_share = pv_ac_avail / re_ac
    pv_grid = min(pv_ac_avail, curt_grid * pv_share)
    wind_grid = curt_grid - pv_grid
    if wind_grid > wind_ac:
        excess = wind_grid - wind_ac
        wind_grid = wind_ac
        pv_grid = min(pv_ac_avail, pv_grid + excess)

    pv_rem = max(0.0, pv_ac_avail - pv_grid)
    wind_rem = max(0.0, wind_ac - wind_grid)
    pv_neg = min(pv_rem, curt_neg * pv_share)
    wind_neg = curt_neg - pv_neg
    if wind_neg > wind_rem:
        excess_n = wind_neg - wind_rem
        wind_neg = wind_rem
        pv_neg = min(pv_rem, pv_neg + excess_n)
    return pv_grid, wind_grid, pv_neg, wind_neg


def _simulate_baseline(inp: _ValidatedInputs) -> _BaselineResult:
    """Simulate PV + Wind + shared grid connection without BESS."""
    n = inp.n_steps
    dt = inp.step_hours
    eta_inv = inp.eta_inverter
    inv_dc_max = inp.pv_inverter_ac_max_kw / eta_inv
    allow_ec = inp.allow_economic_curtailment

    pv_dc_used = [0.0] * n
    pv_dc_to_inv = [0.0] * n
    pv_ac_to_bus = [0.0] * n
    pv_ac_avail_arr = [0.0] * n
    wind_ac_used = [0.0] * n
    grid_export = [0.0] * n
    grid_import = [0.0] * n
    curt_inv = [0.0] * n
    curt_grid = [0.0] * n
    curt_neg = [0.0] * n
    pv_dc_curt = [0.0] * n
    wind_ac_curt = [0.0] * n

    exp_rev_terms: list[float] = []
    imp_cost_terms: list[float] = []
    peak_imp = 0.0
    peak_exp = 0.0

    for t in range(n):
        pv_dc = inp.pv_dc_kw[t]
        wind_ac = inp.wind_ac_kw[t]
        load = inp.site_load_kw[t]
        g_exp_max = inp.grid_export_limit_kw[t]
        g_imp_max = inp.grid_import_limit_kw[t]
        p_exp = inp.export_price_eur_per_kwh[t]
        p_imp = inp.import_price_eur_per_kwh[t]

        clipped_dc = pv_dc - inv_dc_max if pv_dc > inv_dc_max else 0.0
        pv_dc_in_win = pv_dc - clipped_dc
        pv_ac_avail = eta_inv * pv_dc_in_win
        pv_ac_avail_arr[t] = pv_ac_avail
        curt_inv[t] = clipped_dc

        re_ac = pv_ac_avail + wind_ac
        if re_ac >= load:
            surplus = re_ac - load
            cg = surplus - g_exp_max if surplus > g_exp_max else 0.0
            exportable = surplus - cg
            if allow_ec and p_exp < 0.0:
                cn = exportable
                g_exp = 0.0
            else:
                cn = 0.0
                g_exp = exportable
            g_imp = 0.0
            pv_cg, w_cg, pv_cn, w_cn = _split_ac_curtailment(
                pv_ac_avail, wind_ac, cg, cn
            )
            pv_ac_bus = pv_ac_avail - pv_cg - pv_cn
            w_used = wind_ac - w_cg - w_cn
            pv_dc_inv = pv_ac_bus / eta_inv
            pv_dc_curt_total = clipped_dc + (pv_cg + pv_cn) / eta_inv
            w_curt_total = w_cg + w_cn
        else:
            deficit = load - re_ac
            if deficit > g_imp_max + _tol(max(load, g_imp_max)):
                raise ValueError(
                    f"Infeasible site_load_kw at step {t}: deficit ({deficit:.6f} kW) "
                    f"exceeds grid_import_limit_kw ({g_imp_max:.6f} kW)"
                )
            g_imp = min(deficit, g_imp_max) if deficit > g_imp_max else deficit
            g_exp = 0.0
            cg = 0.0
            cn = 0.0
            pv_ac_bus = pv_ac_avail
            w_used = wind_ac
            pv_dc_inv = pv_dc_in_win
            pv_dc_curt_total = clipped_dc
            w_curt_total = 0.0

        pv_dc_used[t] = pv_dc_inv
        pv_dc_to_inv[t] = pv_dc_inv
        pv_ac_to_bus[t] = pv_ac_bus
        wind_ac_used[t] = w_used
        grid_export[t] = g_exp
        grid_import[t] = g_imp
        curt_grid[t] = cg
        curt_neg[t] = cn
        pv_dc_curt[t] = pv_dc_curt_total
        wind_ac_curt[t] = w_curt_total

        if g_imp > peak_imp:
            peak_imp = g_imp
        if g_exp > peak_exp:
            peak_exp = g_exp
        exp_rev_terms.append(g_exp * dt * p_exp)
        imp_cost_terms.append(g_imp * dt * p_imp)

    export_rev = math.fsum(exp_rev_terms)
    import_cost = math.fsum(imp_cost_terms)
    demand_charge = (
        inp.demand_charge_eur_per_kw * peak_imp
        + inp.export_demand_charge_eur_per_kw * peak_exp
    )
    net_rev = export_rev - import_cost - demand_charge
    curt_ac_equiv_mwh = (
        math.fsum(curt_inv) * eta_inv + math.fsum(curt_grid) + math.fsum(curt_neg)
    ) * (dt / 1000.0)
    grid_export_mwh = math.fsum(grid_export) * (dt / 1000.0)

    return _BaselineResult(
        pv_dc_used_kw=pv_dc_used,
        pv_dc_to_inverter_kw=pv_dc_to_inv,
        pv_ac_to_bus_kw=pv_ac_to_bus,
        pv_ac_avail_kw=pv_ac_avail_arr,
        wind_ac_used_kw=wind_ac_used,
        grid_export_kw=grid_export,
        grid_import_kw=grid_import,
        curtailed_inverter_kw=curt_inv,
        curtailed_grid_kw=curt_grid,
        curtailed_negative_price_kw=curt_neg,
        pv_dc_curtailed_kw=pv_dc_curt,
        wind_ac_curtailed_kw=wind_ac_curt,
        export_revenue_eur=export_rev,
        import_cost_eur=import_cost,
        demand_charge_eur=demand_charge,
        net_revenue_eur=net_rev,
        peak_import_kw=peak_imp,
        peak_export_kw=peak_exp,
        total_curtailed_ac_equiv_mwh=curt_ac_equiv_mwh,
        grid_export_mwh=grid_export_mwh,
    )


def _compute_pv_only_export_mwh(inp: _ValidatedInputs) -> float:
    """Compute grid export MWh if only PV (no wind, no BESS) uses the connection."""
    eta_inv = inp.eta_inverter
    inv_dc_max = inp.pv_inverter_ac_max_kw / eta_inv
    allow_ec = inp.allow_economic_curtailment
    exports: list[float] = []
    for t in range(inp.n_steps):
        pv_dc = inp.pv_dc_kw[t]
        pv_ac = eta_inv * (inv_dc_max if pv_dc > inv_dc_max else pv_dc)
        surplus = pv_ac - inp.site_load_kw[t]
        if surplus <= 0.0:
            continue
        if allow_ec and inp.export_price_eur_per_kwh[t] < 0.0:
            continue
        lim = inp.grid_export_limit_kw[t]
        exports.append(lim if surplus > lim else surplus)
    return math.fsum(exports) * (inp.step_hours / 1000.0)


# ---------------------------------------------------------------------------
# Exact piecewise-linear Bellman marginal-value solver
# ---------------------------------------------------------------------------
def _insert_segment(widths: list[float], vals: list[float], w: float, v: float) -> None:
    """Insert ``(w, v)`` into ``(widths, vals)`` keeping ``vals`` descending."""
    if w <= 1e-15:
        return
    n = len(vals)
    idx = 0
    while idx < n and vals[idx] > v:
        idx += 1
    if idx < n and abs(vals[idx] - v) <= 1e-12:
        widths[idx] += w
    elif idx > 0 and abs(vals[idx - 1] - v) <= 1e-12:
        widths[idx - 1] += w
    else:
        widths.insert(idx, w)
        vals.insert(idx, v)


def _compress_segments(widths: list[float], vals: list[float]) -> None:
    """Bound segment count by merging adjacent pairs with smallest value gap."""
    while len(vals) > _MAX_VALUE_SEGMENTS:
        best_i = 0
        best_gap = abs(vals[0] - vals[1])
        for i in range(1, len(vals) - 1):
            gap = abs(vals[i] - vals[i + 1])
            if gap < best_gap:
                best_gap = gap
                best_i = i
        w1 = widths[best_i]
        w2 = widths[best_i + 1]
        w_sum = w1 + w2
        merged_v = (w1 * vals[best_i] + w2 * vals[best_i + 1]) / w_sum
        widths[best_i] = w_sum
        vals[best_i] = merged_v
        del widths[best_i + 1]
        del vals[best_i + 1]


def _apply_bellman_step(
    widths: list[float],
    vals: list[float],
    tiers: _StepTiers,
    e_cap: float,
) -> tuple[list[float], list[float]]:
    """Compute exact backward Bellman update of marginal value function ``V'_t(s)``."""
    cur_w = list(widths)
    cur_v = list(vals)

    # Filter out conflicting overlap if exotic negative import < positive export
    # occurs in the same step (keep discharge/charge non-overlapping in value).
    chg_tiers = tiers.charge_tiers
    dis_tiers = tiers.discharge_tiers
    if chg_tiers and dis_tiers:
        min_c = chg_tiers[0][1]
        max_v = dis_tiers[0][1]
        if min_c < max_v:
            # Keep the direction with stronger marginal value relative to 0
            if max_v >= -min_c:
                chg_tiers = [(w, c) for (w, c) in chg_tiers if c >= max_v]
            else:
                dis_tiers = [(w, v) for (w, v) in dis_tiers if v <= min_c]

    # 1. Apply discharge tiers: insert (D_j, v_j) and truncate right tail to e_cap
    if dis_tiers:
        for d_w, d_v in dis_tiers:
            _insert_segment(cur_w, cur_v, d_w, d_v)
        rem = e_cap
        next_w: list[float] = []
        next_v: list[float] = []
        for wi, vi in zip(cur_w, cur_v):
            if rem <= 1e-15:
                break
            if wi <= rem:
                next_w.append(wi)
                next_v.append(vi)
                rem -= wi
            else:
                next_w.append(rem)
                next_v.append(vi)
                rem = 0.0
        cur_w, cur_v = next_w, next_v

    # 2. Apply charge tiers: insert (U_i, c_i) and pop sum(U_i) from left head
    if chg_tiers:
        total_u = 0.0
        for u_w, u_c in chg_tiers:
            if u_w > 1e-15:
                _insert_segment(cur_w, cur_v, u_w, u_c)
                total_u += u_w
        if total_u > 1e-15:
            skip = total_u
            next_w = []
            next_v = []
            for wi, vi in zip(cur_w, cur_v):
                if skip > 1e-15:
                    if wi <= skip:
                        skip -= wi
                        continue
                    wi = wi - skip
                    skip = 0.0
                next_w.append(wi)
                next_v.append(vi)
            cur_w, cur_v = next_w, next_v

    # Normalize total width strictly to e_cap to prevent cumulative drift
    if cur_w:
        total_w = math.fsum(cur_w)
        drift = e_cap - total_w
        if abs(drift) > 0.0:
            last_w = cur_w[-1] + drift
            if last_w > 0.0:
                cur_w[-1] = last_w
    else:
        cur_w = [e_cap]
        cur_v = [0.0]

    if len(cur_v) > _MAX_VALUE_SEGMENTS:
        _compress_segments(cur_w, cur_v)
    return cur_w, cur_v


def _eval_optimal_charge(
    s: float,
    e_cap: float,
    tiers: list[tuple[float, float]],
    max_u: float,
    next_w: list[float],
    next_v: list[float],
) -> tuple[float, float]:
    """Return ``(optimal_u_soc_kwh, marginal_net_gain_eur)`` moving right from ``s``.

    Evaluates exact cumulative net gain sequentially along physical ``tiers`` so
    non-convex (inverted) outer tiers are only reached after crossing and paying
    every inner tier first.
    """
    room = min(max_u, e_cap - s)
    if room <= 1e-15 or not tiers:
        return 0.0, 0.0

    # Suffix minimum cost for exact early exit once V'_{t+1} cannot beat any later tier
    n_tiers = len(tiers)
    min_rem_cost = [0.0] * n_tiers
    running_min = tiers[-1][1]
    for i in range(n_tiers - 1, -1, -1):
        if tiers[i][1] < running_min:
            running_min = tiers[i][1]
        min_rem_cost[i] = running_min

    # Locate segment containing position s
    pos = 0.0
    seg_idx = 0
    n_seg = len(next_w)
    while seg_idx < n_seg and pos + next_w[seg_idx] <= s + 1e-15:
        pos += next_w[seg_idx]
        seg_idx += 1
    if seg_idx >= n_seg:
        return 0.0, 0.0
    seg_rem = (pos + next_w[seg_idx]) - s

    u_total = 0.0
    best_u = 0.0
    best_gain = 0.0
    delta_since_best = 0.0
    dipped = False
    t_idx = 0
    t_rem, t_cost = tiers[0]

    while room > 1e-15 and seg_idx < n_seg and t_idx < n_tiers:
        mv = next_v[seg_idx]
        if mv <= min_rem_cost[t_idx] + 1e-12:
            break
        take = room
        if seg_rem < take:
            take = seg_rem
        if t_rem < take:
            take = t_rem
        if take > 0.0:
            u_total += take
            delta_since_best += take * (mv - t_cost)
            if mv > t_cost + 1e-12:
                if not dipped or delta_since_best > 1e-12:
                    best_u = u_total
                    best_gain += delta_since_best
                    delta_since_best = 0.0
                    dipped = False
            elif delta_since_best < 0.0:
                dipped = True
            room -= take
            seg_rem -= take
            t_rem -= take
        if seg_rem <= 1e-15:
            seg_idx += 1
            if seg_idx < n_seg:
                seg_rem = next_w[seg_idx]
        if t_rem <= 1e-15:
            t_idx += 1
            if t_idx < n_tiers:
                t_rem, t_cost = tiers[t_idx]

    return best_u, best_gain


def _eval_optimal_discharge(
    s: float,
    tiers: list[tuple[float, float]],
    max_d: float,
    next_w: list[float],
    next_v: list[float],
) -> tuple[float, float]:
    """Return ``(optimal_d_soc_kwh, marginal_net_gain_eur)`` moving left from ``s``.

    Evaluates exact cumulative net gain sequentially along physical ``tiers`` so
    non-concave (inverted) outer tiers are only reached after crossing every
    inner tier first.
    """
    avail = min(max_d, s)
    if avail <= 1e-15 or not tiers:
        return 0.0, 0.0

    # Suffix maximum value for exact early exit once no later tier can beat V'_{t+1}
    n_tiers = len(tiers)
    max_rem_val = [0.0] * n_tiers
    running_max = tiers[-1][1]
    for i in range(n_tiers - 1, -1, -1):
        if tiers[i][1] > running_max:
            running_max = tiers[i][1]
        max_rem_val[i] = running_max

    # Locate segment immediately to the left of s
    pos = 0.0
    seg_idx = 0
    n_seg = len(next_w)
    while seg_idx < n_seg and pos + next_w[seg_idx] < s - 1e-15:
        pos += next_w[seg_idx]
        seg_idx += 1
    if seg_idx >= n_seg:
        seg_idx = n_seg - 1
        seg_rem = next_w[seg_idx]
    else:
        seg_rem = s - pos

    d_total = 0.0
    best_d = 0.0
    best_gain = 0.0
    delta_since_best = 0.0
    dipped = False
    t_idx = 0
    t_rem, t_val = tiers[0]

    while avail > 1e-15 and seg_idx >= 0 and t_idx < n_tiers:
        mv = next_v[seg_idx]
        if max_rem_val[t_idx] <= mv + 1e-12:
            break
        take = avail
        if seg_rem < take:
            take = seg_rem
        if t_rem < take:
            take = t_rem
        if take > 0.0:
            d_total += take
            delta_since_best += take * (t_val - mv)
            if t_val > mv + 1e-12:
                if not dipped or delta_since_best > 1e-12:
                    best_d = d_total
                    best_gain += delta_since_best
                    delta_since_best = 0.0
                    dipped = False
            elif delta_since_best < 0.0:
                dipped = True
            avail -= take
            seg_rem -= take
            t_rem -= take
        if seg_rem <= 1e-15:
            seg_idx -= 1
            if seg_idx >= 0:
                seg_rem = next_w[seg_idx]
        if t_rem <= 1e-15:
            t_idx += 1
            if t_idx < n_tiers:
                t_rem, t_val = tiers[t_idx]

    return best_d, best_gain


# ---------------------------------------------------------------------------
# Tier construction and forward physical dispatch
# ---------------------------------------------------------------------------
def _cap_sequential_tiers(
    raw_tiers: list[tuple[float, float]], cap: float
) -> list[tuple[float, float]]:
    """Truncate sequential tiers in physical order at reachable capacity ``cap``."""
    capped: list[tuple[float, float]] = []
    rem = cap
    for w, price in raw_tiers:
        if rem <= 1e-15:
            break
        take = min(w, rem)
        if take > 1e-15:
            capped.append((take, price))
            rem -= take
    return capped


def _pava_nondecreasing(
    tiers: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Apply Pool-Adjacent-Violators (greatest convex minorant) to charge tiers.

    Merges adjacent sequential tiers whenever ``c_{k+1} <= c_k`` using width-
    weighted average cost so marginal charge costs are non-decreasing and no
    outer tier can be valued without crossing/paying the inner tier first.
    """
    pooled: list[tuple[float, float]] = []
    for w, c in tiers:
        if w <= 1e-15:
            continue
        cur_w, cur_c = w, c
        while pooled and cur_c <= pooled[-1][1] + 1e-12:
            prev_w, prev_c = pooled.pop()
            tot_w = prev_w + cur_w
            cur_c = (prev_w * prev_c + cur_w * cur_c) / tot_w
            cur_w = tot_w
        pooled.append((cur_w, cur_c))
    return pooled


def _pava_nonincreasing_positive(
    tiers: list[tuple[float, float]],
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Apply Pool-Adjacent-Violators (least concave majorant) to discharge tiers.

    Merges adjacent sequential tiers whenever ``v_{k+1} >= v_k`` using width-
    weighted average value, then drops any trailing blocks with non-positive
    average value. Returns ``(pooled_positive_tiers, matching_raw_prefix)``.
    """
    pooled: list[tuple[float, float, int]] = []
    for idx, (w, v) in enumerate(tiers, start=1):
        if w <= 1e-15:
            continue
        cur_w, cur_v, cur_end = w, v, idx
        while pooled and cur_v >= pooled[-1][1] - 1e-12:
            prev_w, prev_v, _ = pooled.pop()
            tot_w = prev_w + cur_w
            cur_v = (prev_w * prev_v + cur_w * cur_v) / tot_w
            cur_w = tot_w
        pooled.append((cur_w, cur_v, cur_end))

    kept = [(w, v, end) for (w, v, end) in pooled if v > 0.0]
    if not kept:
        return [], []
    return [(w, v) for (w, v, _) in kept], tiers[: kept[-1][2]]


def _build_step_tiers(
    inp: _ValidatedInputs,
    base: _BaselineResult,
    e_cap: float,
    peak_import_cap: float | None,
    peak_export_cap: float | None,
    shave_bonus_eur_per_kwh: float,
) -> list[_StepTiers]:
    """Construct exact marginal charge/discharge tiers for each step."""
    n = inp.n_steps
    dt = inp.step_hours
    eta_inv = inp.eta_inverter
    eta_rect = inp.eta_inverter_rectifier
    inv_dc_max = inp.pv_inverter_ac_max_kw / eta_inv
    c_deg = inp.degradation_cost_eur_per_kwh
    is_dc = inp.bess_coupling == "dc"

    eta_c_eff = inp.eta_charge * (inp.eta_dc_dc if is_dc else 1.0)
    eta_d_eff = inp.eta_discharge * (inp.eta_dc_dc if is_dc else 1.0)
    p_chg_max = inp.bess_charge_power_kw
    p_dis_max = inp.bess_discharge_power_kw

    all_tiers: list[_StepTiers] = []

    for t in range(n):
        pv_dc = inp.pv_dc_kw[t]
        wind_ac = inp.wind_ac_kw[t]
        load = inp.site_load_kw[t]
        g_exp_max = inp.grid_export_limit_kw[t]
        g_imp_max = inp.grid_import_limit_kw[t]
        p_exp = inp.export_price_eur_per_kwh[t]
        p_imp = inp.import_price_eur_per_kwh[t]

        g_exp_base = base.grid_export_kw[t]
        g_imp_base = base.grid_import_kw[t]
        pv_dc_inv_base = base.pv_dc_to_inverter_kw[t]

        eff_imp_cap = (
            min(g_imp_max, peak_import_cap)
            if peak_import_cap is not None
            else g_imp_max
        )
        eff_exp_cap = (
            min(g_exp_max, peak_export_cap)
            if peak_export_cap is not None
            else g_exp_max
        )

        # ----- Charge tiers -----
        raw_chg: list[tuple[float, float]] = []
        allow_ac_to_dc_step = False
        max_u_soc = min(p_chg_max * eta_c_eff * dt, e_cap)

        if not is_dc:
            # AC-coupled BESS
            rem_p = p_chg_max
            # Tier 1: Free curtailed AC renewables (grid + negative price)
            free_ac = base.curtailed_grid_kw[t] + base.curtailed_negative_price_kw[t]
            u1_p = min(rem_p, free_ac)
            if u1_p > 1e-15:
                raw_chg.append((u1_p * eta_c_eff * dt, 0.0))
                rem_p -= u1_p
            # Tier 2: Diverted baseline AC export
            u2_p = min(rem_p, g_exp_base)
            if u2_p > 1e-15:
                raw_chg.append((u2_p * eta_c_eff * dt, p_exp / eta_c_eff))
                rem_p -= u2_p
            # Tier 3: Grid import charging (if allowed and within cap)
            if inp.allow_grid_charging and rem_p > 1e-15:
                grid_headroom = max(0.0, eff_imp_cap - g_imp_base)
                u3_p = min(rem_p, grid_headroom)
                if u3_p > 1e-15:
                    raw_chg.append((u3_p * eta_c_eff * dt, p_imp / eta_c_eff))
                    rem_p -= u3_p
        else:
            # DC-coupled BESS
            clipped_dc = pv_dc - inv_dc_max if pv_dc > inv_dc_max else 0.0
            unclipped_dc = pv_dc - clipped_dc
            rem_dc = p_chg_max

            # Tier 1: Free DC-clipped PV (before inverter!)
            u1_dc = min(rem_dc, clipped_dc)
            if u1_dc > 1e-15:
                raw_chg.append((u1_dc * eta_c_eff * dt, 0.0))
                rem_dc -= u1_dc

            # How much PV AC is actually required (cannot be covered by wind alone)?
            pv_ac_pot = unclipped_dc * eta_inv
            pv_ac_needed_total = min(pv_ac_pot, max(0.0, (load + g_exp_base) - wind_ac))
            pv_ac_needed_load = min(pv_ac_pot, max(0.0, load - wind_ac))
            pv_ac_needed_exp = max(0.0, pv_ac_needed_total - pv_ac_needed_load)

            free_unclipped_dc = max(0.0, unclipped_dc - pv_ac_needed_total / eta_inv)
            divert_exp_dc = min(
                unclipped_dc - free_unclipped_dc, pv_ac_needed_exp / eta_inv
            )

            # Tier 2: Free unclipped PV DC (grid/neg curtailed or wind-replaceable)
            u2_dc = min(rem_dc, free_unclipped_dc)
            if u2_dc > 1e-15:
                raw_chg.append((u2_dc * eta_c_eff * dt, 0.0))
                rem_dc -= u2_dc

            # Tier 3: Diverted positive-price PV DC export
            u3_dc = min(rem_dc, divert_exp_dc)
            if u3_dc > 1e-15:
                raw_chg.append((u3_dc * eta_c_eff * dt, (p_exp * eta_inv) / eta_c_eff))
                rem_dc -= u3_dc

            # AC -> DC charging via bidirectional inverter is physically valid
            # when ALL PV DC has been absorbed into DC-BESS (leaving inverter
            # available in rectifier mode) and no PV AC is needed for site load.
            if (
                inp.allow_dc_bess_ac_charge
                and rem_dc > 1e-15
                and inp.pv_inverter_ac_max_kw > 1e-15
                and pv_ac_needed_load <= 1e-12
                and (clipped_dc + unclipped_dc) <= p_chg_max + 1e-12
                and pv_ac_needed_exp <= 1e-12
            ):
                allow_ac_to_dc_step = True
                max_ac_rect = min(inp.pv_inverter_ac_max_kw, rem_dc / eta_rect)
                rem_ac_rect = max_ac_rect
                # Tier 4a: Free excess Wind AC (above load + baseline export)
                wind_excess_free = max(0.0, wind_ac - load - g_exp_base)
                u4_ac = min(rem_ac_rect, wind_excess_free)
                if u4_ac > 1e-15:
                    raw_chg.append((u4_ac * eta_rect * eta_c_eff * dt, 0.0))
                    rem_ac_rect -= u4_ac
                # Tier 4b: Diverted Wind AC export
                wind_exp_avail = max(0.0, min(wind_ac - load, g_exp_base))
                u5_ac = min(rem_ac_rect, wind_exp_avail)
                if u5_ac > 1e-15:
                    raw_chg.append(
                        (
                            u5_ac * eta_rect * eta_c_eff * dt,
                            p_exp / (eta_rect * eta_c_eff),
                        )
                    )
                    rem_ac_rect -= u5_ac
                # Tier 4c: Grid import charging through bidirectional inverter
                if inp.allow_grid_charging and rem_ac_rect > 1e-15:
                    grid_headroom = max(0.0, eff_imp_cap - g_imp_base)
                    u6_ac = min(rem_ac_rect, grid_headroom)
                    if u6_ac > 1e-15:
                        raw_chg.append(
                            (
                                u6_ac * eta_rect * eta_c_eff * dt,
                                p_imp / (eta_rect * eta_c_eff),
                            )
                        )
                        rem_ac_rect -= u6_ac

        # Preserve physical sequential bus order, cap by power & reachable e_cap,
        # and apply PAVA convex-hull pooling for inverted downstream charge tiers.
        raw_chg_capped = _cap_sequential_tiers(raw_chg, max_u_soc)
        chg_tiers = _pava_nondecreasing(raw_chg_capped)
        actual_max_u = math.fsum(w for w, _ in chg_tiers)

        # ----- Discharge tiers -----
        if is_dc:
            inv_dc_headroom = max(0.0, inv_dc_max - pv_dc_inv_base)
            max_dis_dc = min(p_dis_max, inv_dc_headroom)
            max_dis_ac = max_dis_dc * eta_inv
            eta_d_to_ac = eta_d_eff * eta_inv
        else:
            max_dis_ac = p_dis_max
            eta_d_to_ac = eta_d_eff

        raw_dis: list[tuple[float, float]] = []
        # Tier 1: Offset site load import first (peak-shaving portion, then rest).
        # Include even if v_load <= 0 so outer export tiers cannot bypass load offset.
        load_dis_cap = min(max_dis_ac, g_imp_base)
        rem_dis_ac = max(0.0, max_dis_ac - load_dis_cap)
        if load_dis_cap > 1e-15 and eta_d_to_ac > 0.0:
            if (
                peak_import_cap is not None
                and shave_bonus_eur_per_kwh > 0.0
                and g_imp_base > peak_import_cap
            ):
                shave_ac = min(load_dis_cap, g_imp_base - peak_import_cap)
                non_shave_ac = load_dis_cap - shave_ac
                v_shave = (p_imp - c_deg + shave_bonus_eur_per_kwh) * eta_d_to_ac
                if shave_ac > 1e-15:
                    raw_dis.append((shave_ac * dt / eta_d_to_ac, v_shave))
                v_load = (p_imp - c_deg) * eta_d_to_ac
                if non_shave_ac > 1e-15:
                    raw_dis.append((non_shave_ac * dt / eta_d_to_ac, v_load))
            else:
                v_load = (p_imp - c_deg) * eta_d_to_ac
                raw_dis.append((load_dis_cap * dt / eta_d_to_ac, v_load))

        # Tier 2: Grid export surplus using remaining AC discharge power & headroom
        exp_headroom = max(0.0, eff_exp_cap - g_exp_base)
        exp_dis_cap = min(rem_dis_ac, exp_headroom)
        v_exp = (p_exp - c_deg) * eta_d_to_ac
        if exp_dis_cap > 1e-15 and v_exp > 0.0 and eta_d_to_ac > 0.0:
            raw_dis.append((exp_dis_cap * dt / eta_d_to_ac, v_exp))

        # Preserve physical sequential bus order, cap by power & reachable e_cap,
        # and apply PAVA concave-hull pooling for inverted downstream discharge tiers.
        max_d_soc = (
            min(max_dis_ac * dt / eta_d_to_ac, e_cap) if eta_d_to_ac > 0.0 else 0.0
        )
        raw_dis_capped = _cap_sequential_tiers(raw_dis, max_d_soc)
        dis_tiers, raw_dis_kept = _pava_nonincreasing_positive(raw_dis_capped)
        actual_max_d = math.fsum(w for w, _ in dis_tiers)

        all_tiers.append(
            _StepTiers(
                charge_tiers=chg_tiers,
                discharge_tiers=dis_tiers,
                raw_charge_tiers=raw_chg_capped,
                raw_discharge_tiers=raw_dis_kept,
                max_charge_soc_kwh=actual_max_u,
                max_discharge_soc_kwh=actual_max_d,
                allow_ac_to_dc_step=allow_ac_to_dc_step,
            )
        )

    return all_tiers


def _run_zero_bess_dispatch(
    inp: _ValidatedInputs, base: _BaselineResult
) -> _DispatchResult:
    """Wrap the baseline result into a ``_DispatchResult`` with zero BESS flow."""
    n = inp.n_steps
    dt = inp.step_hours
    e_init = inp.soc_init * inp.bess_energy_kwh
    soc_pct_val = (
        (e_init / inp.bess_energy_kwh) * 100.0 if inp.bess_energy_kwh > 0.0 else 0.0
    )
    zeros = [0.0] * n
    step_rev = [
        (
            base.grid_export_kw[t] * inp.export_price_eur_per_kwh[t]
            - base.grid_import_kw[t] * inp.import_price_eur_per_kwh[t]
        )
        * dt
        for t in range(n)
    ]
    return _DispatchResult(
        pv_dc_used_kw=list(base.pv_dc_used_kw),
        pv_dc_to_inverter_kw=list(base.pv_dc_to_inverter_kw),
        pv_dc_to_bess_kw=list(zeros),
        pv_dc_clipped_recovered_kw=list(zeros),
        pv_ac_to_bus_kw=list(base.pv_ac_to_bus_kw),
        wind_ac_used_kw=list(base.wind_ac_used_kw),
        bess_dc_charge_kw=list(zeros),
        bess_dc_discharge_kw=list(zeros),
        bess_ac_charge_kw=list(zeros),
        bess_ac_discharge_kw=list(zeros),
        bess_soc_kwh=[e_init] * n,
        bess_soc_pct=[soc_pct_val] * n,
        grid_export_kw=list(base.grid_export_kw),
        grid_import_kw=list(base.grid_import_kw),
        curtailed_inverter_kw=list(base.curtailed_inverter_kw),
        curtailed_grid_kw=list(base.curtailed_grid_kw),
        curtailed_negative_price_kw=list(base.curtailed_negative_price_kw),
        pv_dc_curtailed_kw=list(base.pv_dc_curtailed_kw),
        wind_ac_curtailed_kw=list(base.wind_ac_curtailed_kw),
        inverter_dc_input_kw=list(base.pv_dc_to_inverter_kw),
        step_net_revenue_eur=step_rev,
        bess_internal_charged_kwh=list(zeros),
        bess_internal_discharged_kwh=list(zeros),
        export_revenue_eur=base.export_revenue_eur,
        import_cost_eur=base.import_cost_eur,
        demand_charge_eur=base.demand_charge_eur,
        degradation_cost_eur=0.0,
        net_revenue_eur=base.net_revenue_eur,
        peak_import_kw=base.peak_import_kw,
        peak_export_kw=base.peak_export_kw,
    )


def _run_bellman_dispatch(
    inp: _ValidatedInputs,
    base: _BaselineResult,
    peak_import_cap: float | None,
    peak_export_cap: float | None,
    shave_bonus_eur_per_kwh: float = 0.0,
) -> _DispatchResult:
    """Solve BESS dispatch via backward marginal-value DP + exact forward physics."""
    n = inp.n_steps
    dt = inp.step_hours
    e_nom = inp.bess_energy_kwh
    e_min = inp.soc_min * e_nom
    e_max = inp.soc_max * e_nom
    e_cap = e_max - e_min
    s_init = inp.soc_init * e_nom - e_min

    if e_cap <= 1e-12 or (
        inp.bess_charge_power_kw <= 1e-12 and inp.bess_discharge_power_kw <= 1e-12
    ):
        return _run_zero_bess_dispatch(inp, base)

    tiers_list = _build_step_tiers(
        inp, base, e_cap, peak_import_cap, peak_export_cap, shave_bonus_eur_per_kwh
    )

    # Backward pass: store next-step marginal value curve (widths, vals) for each t
    next_w_table: list[list[float]] = [[]] * n
    next_v_table: list[list[float]] = [[]] * n

    if inp.enforce_terminal_soc and s_init > 1e-15:
        rem_top = e_cap - s_init
        if rem_top > 1e-15:
            cur_w = [s_init, rem_top]
            cur_v = [_TERMINAL_PENALTY, 0.0]
        else:
            cur_w = [e_cap]
            cur_v = [_TERMINAL_PENALTY]
    else:
        cur_w = [e_cap]
        cur_v = [0.0]

    for t in range(n - 1, -1, -1):
        next_w_table[t] = cur_w
        next_v_table[t] = cur_v
        cur_w, cur_v = _apply_bellman_step(cur_w, cur_v, tiers_list[t], e_cap)

    # Forward physical execution with exact bus balances
    is_dc = inp.bess_coupling == "dc"
    eta_inv = inp.eta_inverter
    eta_rect = inp.eta_inverter_rectifier
    inv_dc_max = inp.pv_inverter_ac_max_kw / eta_inv
    eta_c_eff = inp.eta_charge * (inp.eta_dc_dc if is_dc else 1.0)
    eta_d_eff = inp.eta_discharge * (inp.eta_dc_dc if is_dc else 1.0)
    c_deg = inp.degradation_cost_eur_per_kwh
    allow_ec = inp.allow_economic_curtailment

    pv_dc_used = [0.0] * n
    pv_dc_to_inv = [0.0] * n
    pv_dc_to_bess = [0.0] * n
    pv_dc_clipped_rec = [0.0] * n
    pv_ac_to_bus = [0.0] * n
    wind_ac_used = [0.0] * n
    bess_dc_chg = [0.0] * n
    bess_dc_dis = [0.0] * n
    bess_ac_chg = [0.0] * n
    bess_ac_dis = [0.0] * n
    bess_soc_kwh = [0.0] * n
    bess_soc_pct = [0.0] * n
    grid_export = [0.0] * n
    grid_import = [0.0] * n
    curt_inv = [0.0] * n
    curt_grid = [0.0] * n
    curt_neg = [0.0] * n
    pv_dc_curt = [0.0] * n
    wind_ac_curt = [0.0] * n
    inv_dc_in = [0.0] * n
    step_net_rev = [0.0] * n
    int_chg_kwh = [0.0] * n
    int_dis_kwh = [0.0] * n

    exp_rev_terms: list[float] = []
    imp_cost_terms: list[float] = []
    deg_cost_terms: list[float] = []
    peak_imp = 0.0
    peak_exp = 0.0

    s = s_init

    for t in range(n):
        tiers = tiers_list[t]
        u_opt, u_gain = _eval_optimal_charge(
            s,
            e_cap,
            tiers.raw_charge_tiers,
            tiers.max_charge_soc_kwh,
            next_w_table[t],
            next_v_table[t],
        )
        d_opt, d_gain = _eval_optimal_discharge(
            s,
            tiers.raw_discharge_tiers,
            tiers.max_discharge_soc_kwh,
            next_w_table[t],
            next_v_table[t],
        )

        # Mutually exclusive charge/discharge
        if u_opt > 0.0 and d_opt > 0.0:
            if u_gain >= d_gain:
                d_opt = 0.0
            else:
                u_opt = 0.0

        # Clamp strictly to [0, e_cap] and back-compute exact applied SoC delta
        if u_opt > 0.0:
            s_next = min(e_cap, s + u_opt)
            u_soc = s_next - s
            d_soc = 0.0
        elif d_opt > 0.0:
            s_next = max(0.0, s - d_opt)
            d_soc = s - s_next
            u_soc = 0.0
        else:
            s_next = s
            u_soc = 0.0
            d_soc = 0.0

        pv_dc = inp.pv_dc_kw[t]
        wind_ac = inp.wind_ac_kw[t]
        load = inp.site_load_kw[t]
        g_exp_max = inp.grid_export_limit_kw[t]
        g_imp_max = inp.grid_import_limit_kw[t]
        p_exp = inp.export_price_eur_per_kwh[t]
        p_imp = inp.import_price_eur_per_kwh[t]

        clipped_dc_pot = pv_dc - inv_dc_max if pv_dc > inv_dc_max else 0.0
        unclipped_dc_pot = pv_dc - clipped_dc_pot

        if not is_dc:
            # --- AC-coupled step physics ---
            b_ac_chg = u_soc / (dt * eta_c_eff) if u_soc > 0.0 else 0.0
            b_ac_dis = (d_soc * eta_d_eff) / dt if d_soc > 0.0 else 0.0
            b_dc_chg = 0.0
            b_dc_dis = 0.0
            pv_to_bess = 0.0
            pv_clip_rec = 0.0
            c_inv = clipped_dc_pot
            pv_ac_avail = eta_inv * unclipped_dc_pot

            ac_sink = load + b_ac_chg
            re_ac = pv_ac_avail + wind_ac
            if re_ac + b_ac_dis >= ac_sink:
                g_imp = 0.0
                surplus = (re_ac + b_ac_dis) - ac_sink
                cg = surplus - g_exp_max if surplus > g_exp_max else 0.0
                exportable = surplus - cg
                if allow_ec and p_exp < 0.0 and b_ac_dis <= 1e-12:
                    cn = exportable
                    g_exp = 0.0
                else:
                    cn = 0.0
                    g_exp = exportable
                pv_cg, w_cg, pv_cn, w_cn = _split_ac_curtailment(
                    pv_ac_avail, wind_ac, cg, cn
                )
                pv_ac_bus = pv_ac_avail - pv_cg - pv_cn
                w_used = wind_ac - w_cg - w_cn
                pv_to_inv = pv_ac_bus / eta_inv
                pv_dc_u = pv_to_inv
                pv_dc_c = c_inv + (pv_cg + pv_cn) / eta_inv
                w_curt = w_cg + w_cn
            else:
                g_imp = ac_sink - (re_ac + b_ac_dis)
                if g_imp > g_imp_max and g_imp <= g_imp_max + _tol(g_imp_max):
                    # Adjust tiny floating-point overshoot on grid charge
                    diff = g_imp - g_imp_max
                    b_ac_chg = max(0.0, b_ac_chg - diff)
                    u_soc = b_ac_chg * dt * eta_c_eff
                    s_next = min(e_cap, s + u_soc)
                    u_soc = s_next - s
                    b_ac_chg = u_soc / (dt * eta_c_eff)
                    g_imp = max(0.0, (load + b_ac_chg) - (re_ac + b_ac_dis))
                g_exp = 0.0
                cg = 0.0
                cn = 0.0
                pv_ac_bus = pv_ac_avail
                w_used = wind_ac
                pv_to_inv = unclipped_dc_pot
                pv_dc_u = pv_to_inv
                pv_dc_c = c_inv
                w_curt = 0.0
            i_dc_in = pv_to_inv
        else:
            # --- DC-coupled step physics ---
            if d_soc > 0.0:
                # Discharging DC-BESS through shared PV inverter
                b_dc_dis = (d_soc * eta_d_eff) / dt
                b_ac_dis = eta_inv * b_dc_dis
                b_dc_chg = 0.0
                b_ac_chg = 0.0
                pv_to_bess = 0.0
                pv_clip_rec = 0.0
                c_inv = clipped_dc_pot
                pv_ac_avail = eta_inv * unclipped_dc_pot

                ac_sink = load
                re_ac = pv_ac_avail + wind_ac
                if re_ac + b_ac_dis >= ac_sink:
                    g_imp = 0.0
                    surplus = (re_ac + b_ac_dis) - ac_sink
                    cg = surplus - g_exp_max if surplus > g_exp_max else 0.0
                    exportable = surplus - cg
                    if allow_ec and p_exp < 0.0 and b_ac_dis <= 1e-12:
                        cn = exportable
                        g_exp = 0.0
                    else:
                        cn = 0.0
                        g_exp = exportable
                    pv_cg, w_cg, pv_cn, w_cn = _split_ac_curtailment(
                        pv_ac_avail, wind_ac, cg, cn
                    )
                    pv_ac_bus = pv_ac_avail - pv_cg - pv_cn
                    w_used = wind_ac - w_cg - w_cn
                    pv_to_inv = pv_ac_bus / eta_inv
                    pv_dc_u = pv_to_inv
                    pv_dc_c = c_inv + (pv_cg + pv_cn) / eta_inv
                    w_curt = w_cg + w_cn
                else:
                    g_imp = ac_sink - (re_ac + b_ac_dis)
                    g_exp = 0.0
                    cg = 0.0
                    cn = 0.0
                    pv_ac_bus = pv_ac_avail
                    w_used = wind_ac
                    pv_to_inv = unclipped_dc_pot
                    pv_dc_u = pv_to_inv
                    pv_dc_c = c_inv
                    w_curt = 0.0
                i_dc_in = pv_to_inv + b_dc_dis
            elif u_soc > 0.0:
                # Charging DC-BESS (clipped DC PV first, unclipped DC PV next,
                # then AC -> DC via bidirectional inverter if enabled and needed)
                b_dc_chg = u_soc / (dt * eta_c_eff)
                b_dc_dis = 0.0
                b_ac_dis = 0.0

                pv_clip_rec = min(b_dc_chg, clipped_dc_pot)
                c_inv = clipped_dc_pot - pv_clip_rec
                rem_dc = b_dc_chg - pv_clip_rec

                if rem_dc <= unclipped_dc_pot + 1e-12 or not tiers.allow_ac_to_dc_step:
                    # Pure DC charging: inverter stays in DC -> AC (or idle)
                    pv_unclip_to_bess = min(rem_dc, unclipped_dc_pot)
                    pv_to_bess = pv_clip_rec + pv_unclip_to_bess
                    b_dc_chg = pv_to_bess
                    u_soc = b_dc_chg * dt * eta_c_eff
                    s_next = min(e_cap, s + u_soc)
                    u_soc = s_next - s
                    b_ac_chg = 0.0

                    pv_dc_for_inv = unclipped_dc_pot - pv_unclip_to_bess
                    pv_ac_avail = eta_inv * pv_dc_for_inv
                    ac_sink = load
                    re_ac = pv_ac_avail + wind_ac
                    if re_ac >= ac_sink:
                        g_imp = 0.0
                        surplus = re_ac - ac_sink
                        cg = surplus - g_exp_max if surplus > g_exp_max else 0.0
                        exportable = surplus - cg
                        if allow_ec and p_exp < 0.0:
                            cn = exportable
                            g_exp = 0.0
                        else:
                            cn = 0.0
                            g_exp = exportable
                        pv_cg, w_cg, pv_cn, w_cn = _split_ac_curtailment(
                            pv_ac_avail, wind_ac, cg, cn
                        )
                        pv_ac_bus = pv_ac_avail - pv_cg - pv_cn
                        w_used = wind_ac - w_cg - w_cn
                        pv_to_inv = pv_ac_bus / eta_inv
                        pv_dc_u = pv_to_bess + pv_to_inv
                        pv_dc_c = c_inv + (pv_cg + pv_cn) / eta_inv
                        w_curt = w_cg + w_cn
                    else:
                        g_imp = ac_sink - re_ac
                        g_exp = 0.0
                        cg = 0.0
                        cn = 0.0
                        pv_ac_bus = pv_ac_avail
                        w_used = wind_ac
                        pv_to_inv = pv_dc_for_inv
                        pv_dc_u = pv_to_bess + pv_to_inv
                        pv_dc_c = c_inv
                        w_curt = 0.0
                    i_dc_in = pv_to_inv
                else:
                    # Bidirectional inverter in AC -> DC rectifier mode
                    pv_unclip_to_bess = unclipped_dc_pot
                    pv_to_bess = pv_clip_rec + pv_unclip_to_bess
                    ac_to_dc_dc = max(0.0, b_dc_chg - pv_to_bess)
                    b_ac_chg = ac_to_dc_dc / eta_rect
                    pv_to_inv = 0.0
                    pv_ac_bus = 0.0
                    i_dc_in = 0.0
                    pv_dc_u = pv_to_bess
                    pv_dc_c = c_inv

                    ac_sink = load + b_ac_chg
                    if wind_ac >= ac_sink:
                        g_imp = 0.0
                        surplus = wind_ac - ac_sink
                        cg = surplus - g_exp_max if surplus > g_exp_max else 0.0
                        exportable = surplus - cg
                        if allow_ec and p_exp < 0.0:
                            cn = exportable
                            g_exp = 0.0
                        else:
                            cn = 0.0
                            g_exp = exportable
                        w_curt = cg + cn
                        w_used = wind_ac - w_curt
                    else:
                        g_imp = ac_sink - wind_ac
                        if g_imp > g_imp_max and g_imp <= g_imp_max + _tol(g_imp_max):
                            diff = g_imp - g_imp_max
                            b_ac_chg = max(0.0, b_ac_chg - diff)
                            b_dc_chg = pv_to_bess + eta_rect * b_ac_chg
                            u_soc = b_dc_chg * dt * eta_c_eff
                            s_next = min(e_cap, s + u_soc)
                            u_soc = s_next - s
                            b_dc_chg = u_soc / (dt * eta_c_eff)
                            b_ac_chg = max(0.0, b_dc_chg - pv_to_bess) / eta_rect
                            g_imp = max(0.0, (load + b_ac_chg) - wind_ac)
                        g_exp = 0.0
                        cg = 0.0
                        cn = 0.0
                        w_used = wind_ac
                        w_curt = 0.0
            else:
                # Idle DC-BESS step: identical to baseline
                b_dc_chg = 0.0
                b_dc_dis = 0.0
                b_ac_chg = 0.0
                b_ac_dis = 0.0
                pv_to_bess = 0.0
                pv_clip_rec = 0.0
                pv_to_inv = base.pv_dc_to_inverter_kw[t]
                pv_dc_u = base.pv_dc_used_kw[t]
                pv_ac_bus = base.pv_ac_to_bus_kw[t]
                w_used = base.wind_ac_used_kw[t]
                g_exp = base.grid_export_kw[t]
                g_imp = base.grid_import_kw[t]
                c_inv = base.curtailed_inverter_kw[t]
                cg = base.curtailed_grid_kw[t]
                cn = base.curtailed_negative_price_kw[t]
                pv_dc_c = base.pv_dc_curtailed_kw[t]
                w_curt = base.wind_ac_curtailed_kw[t]
                i_dc_in = pv_to_inv

        s = s_next
        soc_kwh_val = e_min + s
        soc_pct_val = (soc_kwh_val / e_nom) * 100.0 if e_nom > 0.0 else 0.0

        pv_dc_used[t] = pv_dc_u
        pv_dc_to_inv[t] = pv_to_inv
        pv_dc_to_bess[t] = pv_to_bess
        pv_dc_clipped_rec[t] = pv_clip_rec
        pv_ac_to_bus[t] = pv_ac_bus
        wind_ac_used[t] = w_used
        bess_dc_chg[t] = b_dc_chg
        bess_dc_dis[t] = b_dc_dis
        bess_ac_chg[t] = b_ac_chg
        bess_ac_dis[t] = b_ac_dis
        bess_soc_kwh[t] = soc_kwh_val
        bess_soc_pct[t] = soc_pct_val
        grid_export[t] = g_exp
        grid_import[t] = g_imp
        curt_inv[t] = c_inv
        curt_grid[t] = cg
        curt_neg[t] = cn
        pv_dc_curt[t] = pv_dc_c
        wind_ac_curt[t] = w_curt
        inv_dc_in[t] = i_dc_in
        int_chg_kwh[t] = u_soc
        int_dis_kwh[t] = d_soc

        if g_imp > peak_imp:
            peak_imp = g_imp
        if g_exp > peak_exp:
            peak_exp = g_exp

        e_rev = g_exp * dt * p_exp
        i_cost = g_imp * dt * p_imp
        d_cost = b_ac_dis * dt * c_deg
        exp_rev_terms.append(e_rev)
        imp_cost_terms.append(i_cost)
        deg_cost_terms.append(d_cost)
        step_net_rev[t] = e_rev - i_cost - d_cost

    export_rev = math.fsum(exp_rev_terms)
    import_cost = math.fsum(imp_cost_terms)
    deg_cost = math.fsum(deg_cost_terms)
    demand_charge = (
        inp.demand_charge_eur_per_kw * peak_imp
        + inp.export_demand_charge_eur_per_kw * peak_exp
    )
    net_rev = export_rev - import_cost - demand_charge - deg_cost

    return _DispatchResult(
        pv_dc_used_kw=pv_dc_used,
        pv_dc_to_inverter_kw=pv_dc_to_inv,
        pv_dc_to_bess_kw=pv_dc_to_bess,
        pv_dc_clipped_recovered_kw=pv_dc_clipped_rec,
        pv_ac_to_bus_kw=pv_ac_to_bus,
        wind_ac_used_kw=wind_ac_used,
        bess_dc_charge_kw=bess_dc_chg,
        bess_dc_discharge_kw=bess_dc_dis,
        bess_ac_charge_kw=bess_ac_chg,
        bess_ac_discharge_kw=bess_ac_dis,
        bess_soc_kwh=bess_soc_kwh,
        bess_soc_pct=bess_soc_pct,
        grid_export_kw=grid_export,
        grid_import_kw=grid_import,
        curtailed_inverter_kw=curt_inv,
        curtailed_grid_kw=curt_grid,
        curtailed_negative_price_kw=curt_neg,
        pv_dc_curtailed_kw=pv_dc_curt,
        wind_ac_curtailed_kw=wind_ac_curt,
        inverter_dc_input_kw=inv_dc_in,
        step_net_revenue_eur=step_net_rev,
        bess_internal_charged_kwh=int_chg_kwh,
        bess_internal_discharged_kwh=int_dis_kwh,
        export_revenue_eur=export_rev,
        import_cost_eur=import_cost,
        demand_charge_eur=demand_charge,
        degradation_cost_eur=deg_cost,
        net_revenue_eur=net_rev,
        peak_import_kw=peak_imp,
        peak_export_kw=peak_exp,
    )


def _optimize_dispatch(inp: _ValidatedInputs, base: _BaselineResult) -> _DispatchResult:
    """Run optimal energy + demand-charge dispatch with guaranteed baseline dominance."""
    has_imp_dc = inp.demand_charge_eur_per_kw > 0.0
    has_exp_dc = inp.export_demand_charge_eur_per_kw > 0.0

    imp_cap_base = base.peak_import_kw if has_imp_dc else None
    exp_cap_base = base.peak_export_kw if has_exp_dc else None

    best = _run_bellman_dispatch(inp, base, imp_cap_base, exp_cap_base)

    # Also test uncapped export when export demand charge is small compared to arbitrage
    if has_exp_dc:
        cand_uncapped = _run_bellman_dispatch(inp, base, imp_cap_base, None)
        if cand_uncapped.net_revenue_eur > best.net_revenue_eur:
            best = cand_uncapped

    # If import demand charge applies and baseline has non-zero import peak,
    # search candidate shaved peak targets to capture peak-shaving savings.
    if (
        has_imp_dc
        and base.peak_import_kw > 1e-9
        and inp.bess_energy_kwh * (inp.soc_max - inp.soc_min) > 1e-12
        and inp.bess_discharge_power_kw > 1e-12
    ):
        is_dc = inp.bess_coupling == "dc"
        max_ac_dis = (
            min(
                inp.bess_discharge_power_kw * inp.eta_inverter,
                inp.pv_inverter_ac_max_kw,
            )
            if is_dc
            else inp.bess_discharge_power_kw
        )
        max_shave = min(base.peak_import_kw, max_ac_dis)
        if max_shave > 1e-9:
            shave_bonus = inp.demand_charge_eur_per_kw / inp.step_hours
            for frac in (0.25, 0.5, 0.75, 1.0):
                target_cap = max(0.0, base.peak_import_kw - frac * max_shave)
                cand = _run_bellman_dispatch(
                    inp,
                    base,
                    target_cap,
                    exp_cap_base,
                    shave_bonus_eur_per_kwh=shave_bonus,
                )
                if cand.net_revenue_eur > best.net_revenue_eur:
                    best = cand

    # Strict baseline-delta dominance guard: never return worse than baseline
    if best.net_revenue_eur < base.net_revenue_eur:
        return _run_zero_bess_dispatch(inp, base)

    return best


# ---------------------------------------------------------------------------
# Conservation diagnostics & KPI aggregation
# ---------------------------------------------------------------------------
def _check_conservation(
    inp: _ValidatedInputs, disp: _DispatchResult
) -> dict[str, float | bool]:
    """Verify exact per-step DC/AC/renewable balances and cumulative SoC conservation."""
    n = inp.n_steps
    is_dc = inp.bess_coupling == "dc"
    eta_rect = inp.eta_inverter_rectifier

    max_dc_err = 0.0
    max_ac_err = 0.0
    max_pv_err = 0.0
    max_wind_err = 0.0
    max_power_scale = 1.0

    for t in range(n):
        pv_dc = inp.pv_dc_kw[t]
        wind_ac = inp.wind_ac_kw[t]
        load = inp.site_load_kw[t]

        if is_dc:
            dc_lhs = (
                disp.pv_dc_used_kw[t]
                + disp.bess_dc_discharge_kw[t]
                + eta_rect * disp.bess_ac_charge_kw[t]
            )
            dc_rhs = disp.inverter_dc_input_kw[t] + disp.bess_dc_charge_kw[t]
            dc_err = abs(dc_lhs - dc_rhs)
            if dc_err > max_dc_err:
                max_dc_err = dc_err

        ac_lhs = (
            disp.pv_ac_to_bus_kw[t]
            + disp.wind_ac_used_kw[t]
            + disp.bess_ac_discharge_kw[t]
            + disp.grid_import_kw[t]
        )
        ac_rhs = load + disp.bess_ac_charge_kw[t] + disp.grid_export_kw[t]
        ac_err = abs(ac_lhs - ac_rhs)
        if ac_err > max_ac_err:
            max_ac_err = ac_err

        pv_err = abs(pv_dc - (disp.pv_dc_used_kw[t] + disp.pv_dc_curtailed_kw[t]))
        if pv_err > max_pv_err:
            max_pv_err = pv_err

        w_err = abs(wind_ac - (disp.wind_ac_used_kw[t] + disp.wind_ac_curtailed_kw[t]))
        if w_err > max_wind_err:
            max_wind_err = w_err

        step_scale = max(pv_dc, wind_ac, load, ac_lhs, ac_rhs)
        if step_scale > max_power_scale:
            max_power_scale = step_scale

    e_init = inp.soc_init * inp.bess_energy_kwh
    e_final = disp.bess_soc_kwh[-1]
    total_int_chg = math.fsum(disp.bess_internal_charged_kwh)
    total_int_dis = math.fsum(disp.bess_internal_discharged_kwh)
    soc_err = abs((e_final - e_init) - (total_int_chg - total_int_dis))
    soc_scale = max(1.0, inp.bess_energy_kwh, total_int_chg, total_int_dis)

    p_tol = _tol(max_power_scale)
    e_tol = _tol(soc_scale)
    all_ok = (
        max_dc_err <= p_tol
        and max_ac_err <= p_tol
        and max_pv_err <= p_tol
        and max_wind_err <= p_tol
        and soc_err <= e_tol
    )

    return {
        "max_dc_bus_balance_error_kw": max_dc_err,
        "max_ac_bus_balance_error_kw": max_ac_err,
        "max_pv_dc_balance_error_kw": max_pv_err,
        "max_wind_ac_balance_error_kw": max_wind_err,
        "bess_soc_energy_balance_error_kwh": soc_err,
        "power_balance_tolerance_kw": p_tol,
        "soc_balance_tolerance_kwh": e_tol,
        "all_balances_conserved": all_ok,
    }


def _build_output_dict(
    inp: _ValidatedInputs,
    base: _BaselineResult,
    disp: _DispatchResult,
    pv_only_export_mwh: float,
    conservation: dict[str, float | bool],
) -> dict[str, Any]:
    """Assemble complete structured output dictionary."""
    dt = inp.step_hours
    kwh_to_mwh = dt / 1000.0
    eta_inv = inp.eta_inverter
    is_dc = inp.bess_coupling == "dc"

    pv_dc_avail_mwh = math.fsum(inp.pv_dc_kw) * kwh_to_mwh
    pv_dc_used_mwh = math.fsum(disp.pv_dc_used_kw) * kwh_to_mwh
    pv_ac_to_bus_mwh = math.fsum(disp.pv_ac_to_bus_kw) * kwh_to_mwh
    pv_dc_to_bess_mwh = math.fsum(disp.pv_dc_to_bess_kw) * kwh_to_mwh
    pv_dc_clipped_rec_mwh = math.fsum(disp.pv_dc_clipped_recovered_kw) * kwh_to_mwh
    wind_ac_avail_mwh = math.fsum(inp.wind_ac_kw) * kwh_to_mwh
    wind_ac_used_mwh = math.fsum(disp.wind_ac_used_kw) * kwh_to_mwh
    site_load_mwh = math.fsum(inp.site_load_kw) * kwh_to_mwh
    grid_export_mwh = math.fsum(disp.grid_export_kw) * kwh_to_mwh
    grid_import_mwh = math.fsum(disp.grid_import_kw) * kwh_to_mwh

    bess_charged_port_mwh = (
        math.fsum(disp.bess_dc_charge_kw) * kwh_to_mwh
        if is_dc
        else math.fsum(disp.bess_ac_charge_kw) * kwh_to_mwh
    )
    bess_discharged_ac_mwh = math.fsum(disp.bess_ac_discharge_kw) * kwh_to_mwh
    total_int_chg_mwh = math.fsum(disp.bess_internal_charged_kwh) / 1000.0
    total_int_dis_mwh = math.fsum(disp.bess_internal_discharged_kwh) / 1000.0
    bess_discharged_port_mwh = (
        math.fsum(disp.bess_dc_discharge_kw) * kwh_to_mwh
        if is_dc
        else bess_discharged_ac_mwh
    )
    bess_losses_mwh = max(
        0.0,
        (bess_charged_port_mwh - total_int_chg_mwh)
        + (total_int_dis_mwh - bess_discharged_port_mwh),
    )

    curt_inv_dc_mwh = math.fsum(disp.curtailed_inverter_kw) * kwh_to_mwh
    curt_inv_ac_eq_mwh = curt_inv_dc_mwh * eta_inv
    curt_grid_mwh = math.fsum(disp.curtailed_grid_kw) * kwh_to_mwh
    curt_neg_mwh = math.fsum(disp.curtailed_negative_price_kw) * kwh_to_mwh
    total_curt_ac_eq_mwh = curt_inv_ac_eq_mwh + curt_grid_mwh + curt_neg_mwh

    potential_re_ac_eq_mwh = pv_dc_avail_mwh * eta_inv + wind_ac_avail_mwh
    curtailment_rate_pct = (
        (total_curt_ac_eq_mwh / potential_re_ac_eq_mwh) * 100.0
        if potential_re_ac_eq_mwh > 0.0
        else 0.0
    )
    baseline_curtailment_rate_pct = (
        (base.total_curtailed_ac_equiv_mwh / potential_re_ac_eq_mwh) * 100.0
        if potential_re_ac_eq_mwh > 0.0
        else 0.0
    )
    recovered_curtailment_mwh = max(
        0.0, base.total_curtailed_ac_equiv_mwh - total_curt_ac_eq_mwh
    )
    recovered_curtailment_pct = (
        (recovered_curtailment_mwh / base.total_curtailed_ac_equiv_mwh) * 100.0
        if base.total_curtailed_ac_equiv_mwh > 0.0
        else 0.0
    )

    bess_efc = (
        (total_int_dis_mwh * 1000.0) / inp.bess_energy_kwh
        if inp.bess_energy_kwh > 0.0
        else 0.0
    )

    # Negative-price export loss avoided (EUR)
    neg_loss_avoided_terms: list[float] = []
    neg_curt_loss_avoided_terms: list[float] = []
    for t in range(inp.n_steps):
        p_exp = inp.export_price_eur_per_kwh[t]
        if p_exp < 0.0:
            neg_price = -p_exp
            neg_curt_loss_avoided_terms.append(
                disp.curtailed_negative_price_kw[t] * dt * neg_price
            )
            potential_exp = min(
                max(
                    0.0,
                    base.pv_ac_avail_kw[t] + inp.wind_ac_kw[t] - inp.site_load_kw[t],
                ),
                inp.grid_export_limit_kw[t],
            )
            avoided_kw = max(0.0, potential_exp - disp.grid_export_kw[t])
            neg_loss_avoided_terms.append(avoided_kw * dt * neg_price)

    neg_loss_avoided_eur = math.fsum(neg_loss_avoided_terms)
    neg_curt_loss_avoided_eur = math.fsum(neg_curt_loss_avoided_terms)

    # Cable-pooling KPIs
    export_capacity_mwh = math.fsum(inp.grid_export_limit_kw) * kwh_to_mwh
    if export_capacity_mwh > 0.0:
        util_pv_only_pct = (pv_only_export_mwh / export_capacity_mwh) * 100.0
        util_pv_wind_pct = (base.grid_export_mwh / export_capacity_mwh) * 100.0
        util_hybrid_pct = (grid_export_mwh / export_capacity_mwh) * 100.0
    else:
        util_pv_only_pct = 0.0
        util_pv_wind_pct = 0.0
        util_hybrid_pct = 0.0

    effective_grid_conn_kw = max(inp.grid_export_limit_kw)
    mean_grid_export_limit_kw = math.fsum(inp.grid_export_limit_kw) / inp.n_steps
    combined_peak_kw = inp.pv_installed_kwp + inp.wind_installed_kw
    pv_ac_peak_kw = min(inp.pv_installed_kwp * eta_inv, inp.pv_inverter_ac_max_kw)
    combined_ac_peak_kw = pv_ac_peak_kw + inp.wind_installed_kw

    oversizing_ratio = (
        combined_peak_kw / effective_grid_conn_kw
        if effective_grid_conn_kw > 0.0
        else 0.0
    )
    ac_oversizing_ratio = (
        combined_ac_peak_kw / effective_grid_conn_kw
        if effective_grid_conn_kw > 0.0
        else 0.0
    )
    dc_ac_ratio = (
        inp.pv_installed_kwp / inp.pv_inverter_ac_max_kw
        if inp.pv_inverter_ac_max_kw > 0.0
        else 0.0
    )
    avoided_grid_expansion_kw = max(0.0, combined_ac_peak_kw - effective_grid_conn_kw)
    avoided_grid_expansion_capex_eur = (
        avoided_grid_expansion_kw * inp.grid_expansion_capex_eur_per_kw
    )

    e_nom = inp.bess_energy_kwh
    return {
        "timeseries": {
            "pv_dc_kw": list(inp.pv_dc_kw),
            "pv_dc_used_kw": disp.pv_dc_used_kw,
            "pv_dc_to_inverter_kw": disp.pv_dc_to_inverter_kw,
            "pv_dc_to_bess_kw": disp.pv_dc_to_bess_kw,
            "pv_ac_to_bus_kw": disp.pv_ac_to_bus_kw,
            "wind_ac_kw": list(inp.wind_ac_kw),
            "wind_ac_used_kw": disp.wind_ac_used_kw,
            "site_load_kw": list(inp.site_load_kw),
            "bess_dc_charge_kw": disp.bess_dc_charge_kw,
            "bess_dc_discharge_kw": disp.bess_dc_discharge_kw,
            "bess_ac_charge_kw": disp.bess_ac_charge_kw,
            "bess_ac_discharge_kw": disp.bess_ac_discharge_kw,
            "bess_soc_kwh": disp.bess_soc_kwh,
            "bess_soc_pct": disp.bess_soc_pct,
            "grid_export_kw": disp.grid_export_kw,
            "grid_import_kw": disp.grid_import_kw,
            "grid_export_limit_kw": list(inp.grid_export_limit_kw),
            "grid_import_limit_kw": list(inp.grid_import_limit_kw),
            "curtailed_inverter_kw": disp.curtailed_inverter_kw,
            "curtailed_grid_kw": disp.curtailed_grid_kw,
            "curtailed_negative_price_kw": disp.curtailed_negative_price_kw,
            "pv_dc_curtailed_kw": disp.pv_dc_curtailed_kw,
            "wind_ac_curtailed_kw": disp.wind_ac_curtailed_kw,
            "inverter_dc_input_kw": disp.inverter_dc_input_kw,
            "net_revenue_eur": disp.step_net_revenue_eur,
        },
        "energy_summary": {
            "pv_dc_available_mwh": pv_dc_avail_mwh,
            "pv_dc_used_mwh": pv_dc_used_mwh,
            "pv_ac_to_bus_mwh": pv_ac_to_bus_mwh,
            "pv_dc_to_bess_mwh": pv_dc_to_bess_mwh,
            "pv_dc_clipped_recovered_mwh": pv_dc_clipped_rec_mwh,
            "wind_ac_available_mwh": wind_ac_avail_mwh,
            "wind_ac_used_mwh": wind_ac_used_mwh,
            "site_load_mwh": site_load_mwh,
            "grid_export_mwh": grid_export_mwh,
            "grid_import_mwh": grid_import_mwh,
            "bess_charged_mwh": bess_charged_port_mwh,
            "bess_discharged_mwh": bess_discharged_ac_mwh,
            "bess_losses_mwh": bess_losses_mwh,
            "curtailed_inverter_dc_mwh": curt_inv_dc_mwh,
            "curtailed_inverter_ac_equiv_mwh": curt_inv_ac_eq_mwh,
            "curtailed_grid_mwh": curt_grid_mwh,
            "curtailed_negative_price_mwh": curt_neg_mwh,
            "total_curtailed_ac_equiv_mwh": total_curt_ac_eq_mwh,
            "baseline_total_curtailed_ac_equiv_mwh": base.total_curtailed_ac_equiv_mwh,
            "curtailment_rate_pct": curtailment_rate_pct,
            "baseline_curtailment_rate_pct": baseline_curtailment_rate_pct,
            "recovered_curtailment_mwh": recovered_curtailment_mwh,
            "recovered_curtailment_pct": recovered_curtailment_pct,
            "bess_equivalent_full_cycles": bess_efc,
        },
        "financial_summary": {
            "export_revenue_eur": disp.export_revenue_eur,
            "import_cost_eur": disp.import_cost_eur,
            "demand_charge_eur": disp.demand_charge_eur,
            "degradation_cost_eur": disp.degradation_cost_eur,
            "hybrid_net_revenue_eur": disp.net_revenue_eur,
            "baseline_no_bess_net_revenue_eur": base.net_revenue_eur,
            "bess_value_uplift_eur": disp.net_revenue_eur - base.net_revenue_eur,
            "negative_price_loss_avoided_eur": neg_loss_avoided_eur,
            "negative_price_curtailment_loss_avoided_eur": neg_curt_loss_avoided_eur,
            "peak_import_kw": disp.peak_import_kw,
            "baseline_peak_import_kw": base.peak_import_kw,
            "peak_import_reduction_kw": base.peak_import_kw - disp.peak_import_kw,
            "peak_export_kw": disp.peak_export_kw,
            "baseline_peak_export_kw": base.peak_export_kw,
        },
        "cable_pooling_kpis": {
            "connection_utilization_pv_only_pct": util_pv_only_pct,
            "connection_utilization_pv_wind_pct": util_pv_wind_pct,
            "connection_utilization_hybrid_pct": util_hybrid_pct,
            "connection_utilization_uplift_cable_pooling_pp": (
                util_pv_wind_pct - util_pv_only_pct
            ),
            "connection_utilization_uplift_bess_pp": (
                util_hybrid_pct - util_pv_wind_pct
            ),
            "effective_grid_connection_kw": effective_grid_conn_kw,
            "mean_grid_export_limit_kw": mean_grid_export_limit_kw,
            "pv_installed_kwp": inp.pv_installed_kwp,
            "wind_installed_kw": inp.wind_installed_kw,
            "combined_renewable_peak_kw": combined_peak_kw,
            "grid_connection_oversizing_ratio": oversizing_ratio,
            "ac_connection_oversizing_ratio": ac_oversizing_ratio,
            "dc_ac_inverter_ratio": dc_ac_ratio,
            "avoided_grid_expansion_kw": avoided_grid_expansion_kw,
            "avoided_grid_expansion_capex_eur": avoided_grid_expansion_capex_eur,
        },
        "conservation": conservation,
        "metadata": {
            "steps": inp.n_steps,
            "step_hours": inp.step_hours,
            "bess_coupling": inp.bess_coupling,
            "allow_dc_bess_ac_charge": inp.allow_dc_bess_ac_charge,
            "allow_grid_charging": inp.allow_grid_charging,
            "allow_economic_curtailment": inp.allow_economic_curtailment,
            "enforce_terminal_soc": inp.enforce_terminal_soc,
            "soc_init_kwh": inp.soc_init * e_nom,
            "soc_final_kwh": disp.bess_soc_kwh[-1],
            "soc_min_kwh": inp.soc_min * e_nom,
            "soc_max_kwh": inp.soc_max * e_nom,
        },
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def simulate_cable_pooling_hybrid(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate NL/EU cable pooling hybrid PV + Wind + DC/AC-coupled BESS dispatch.

    Args:
        params: Input configuration mapping containing:
            - ``pv_dc_kw`` (Sequence[float], optional if ``wind_ac_kw`` provided):
              DC solar PV available generation per step [kW].
            - ``wind_ac_kw`` (Sequence[float], optional if ``pv_dc_kw`` provided):
              AC wind available generation per step [kW].
            - ``pv_inverter_ac_max_kw`` (float, optional): PV inverter AC cap [kW].
            - ``eta_inverter`` (float, default 0.97): PV inverter DC->AC efficiency
              in ``(0, 1]``.
            - ``eta_inverter_rectifier`` (float, optional): Bidirectional inverter
              AC->DC efficiency in ``(0, 1]`` (defaults to ``eta_inverter``).
            - ``site_load_kw`` (Sequence[float], optional): Local AC electrical load
              per step [kW].
            - ``grid_export_limit_kw`` (float | Sequence[float]): Shared grid
              connection export cap (scalar or dynamic non-firm profile) [kW].
            - ``grid_import_limit_kw`` (float | Sequence[float], optional): Shared
              grid import cap [kW] (defaults to ``grid_export_limit_kw``).
            - ``export_price_eur_per_kwh`` (float | Sequence[float]): Export price
              per step [EUR/kWh] (may be negative).
            - ``import_price_eur_per_kwh`` (float | Sequence[float], optional):
              Import price per step [EUR/kWh] (defaults to export price).
            - ``step_hours`` (float, default 1.0): Duration of each step [h].
            - ``bess_coupling`` (Literal["dc", "ac"], default "ac"): BESS topology.
            - ``bess_energy_kwh`` (float, default 0.0): Nominal BESS energy [kWh].
            - ``bess_power_kw`` (float, default 0.0): Symmetric BESS power [kW].
            - ``bess_charge_power_kw`` / ``bess_discharge_power_kw`` (float,
              optional): Asymmetric charge/discharge power limits [kW].
            - ``soc_min`` (float, default 0.1), ``soc_max`` (float, default 0.9),
              ``soc_init`` (float, default ``soc_min``): Fractional SoC bounds.
            - ``eta_charge`` / ``eta_discharge`` (float, default 0.95): BESS
              one-way efficiencies in ``(0, 1]``.
            - ``eta_dc_dc`` (float, default 1.0): DC/DC converter efficiency in
              ``(0, 1]`` for DC-coupled BESS.
            - ``degradation_cost_eur_per_kwh`` (float, default 0.0): Marginal cycling
              cost per AC kWh discharged [EUR/kWh].
            - ``demand_charge_eur_per_kw`` (float, default 0.0): Peak import demand
              charge [EUR/kW].
            - ``export_demand_charge_eur_per_kw`` (float, default 0.0): Peak export
              demand charge [EUR/kW].
            - ``grid_expansion_capex_eur_per_kw`` (float, default 0.0): Unit grid
              connection upgrade CAPEX [EUR/kW].
            - ``pv_installed_kwp`` / ``wind_installed_kw`` (float, optional):
              Nameplate capacities [kWp / kW] for oversizing and CAPEX KPIs.
            - ``allow_grid_charging`` (bool, default True): Allow BESS charging from
              grid imports.
            - ``allow_dc_bess_ac_charge`` (bool, default True): Allow DC-coupled BESS
              charging from AC bus through the bidirectional inverter.
            - ``allow_economic_curtailment`` (bool, default True): Voluntarily
              curtail renewable exports during negative export-price steps.
            - ``enforce_terminal_soc`` (bool, default False): Require terminal SoC
              ``>= soc_init``.

    Returns:
        Structured dictionary with keys ``timeseries``, ``energy_summary``,
        ``financial_summary``, ``cable_pooling_kpis``, ``conservation``, and
        ``metadata``.

    Raises:
        ValueError: If any input fails strict type, finiteness, range, length,
            or load-feasibility validation.
    """
    inp = _parse_and_validate_inputs(params)
    base = _simulate_baseline(inp)
    disp = _optimize_dispatch(inp, base)
    pv_only_export_mwh = _compute_pv_only_export_mwh(inp)
    conservation = _check_conservation(inp, disp)
    return _build_output_dict(inp, base, disp, pv_only_export_mwh, conservation)
