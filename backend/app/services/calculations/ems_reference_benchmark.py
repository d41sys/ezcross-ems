"""Independent open-source EMS tool reference LP formulations and benchmark.

Pure calculation module (no DB, no filesystem, no network, no side effects;
dict-in / dict-out) comparing ``ezcross-ems`` dispatch against three published
open-source energy-system optimisation formulations solved via HiGHS:

1. **PyPSA ``StorageUnit``** (Brown et al. 2018):
   Single-bus Kirchhoff balance with ``StorageUnit`` charging/discharging,
   compounded hourly ``standing_loss``, and optional ``cyclic_state_of_charge``
   (either fixed-terminal return ``E[H-1] == E_init`` or native periodic wrap
   ``E[0] = (1 - l)^dt * E[H-1] + ...``).

2. **oemof.solph ``GenericStorage``** (Krien et al. 2020):
   Explicit ``Bus`` inflow/outflow balance with ``Source``/``Sink`` flows and
   ``H + 1`` explicit storage content variables ``C[0..H]``, ``loss_rate``,
   optional fixed storage losses, and ``balanced=True/False`` (``C[H] == C[0]``).

3. **EMHASS / REopt behind-the-meter economic dispatch** (Lhardy; NREL REopt):
   Behind-the-meter balance with optional PV curtailment (for negative feed-in
   prices), battery full-equivalent-cycle degradation cost ``EUR/kWh``, peak
   import epigraph variable ``P_peak`` for demand charges ``EUR/kW``, and
   configurable terminal SoC constraint.

When conventions are harmonized (cost-minimizing objective, free terminal SoC,
zero standing loss, zero degradation cost, zero demand charge, no PV
curtailment), all four sparse LP formulations are mathematically equivalent
and agree to machine precision (``< 1e-9 EUR``). Native convention differences
are decomposed into exact additive waterfalls with zero unexplained residual.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.optimize import linprog as _scipy_linprog  # type: ignore[import-untyped]
from scipy.sparse import csc_matrix  # type: ignore[import-untyped]

_RESIDUAL_TOLERANCE = 1e-5
_LP_AGREEMENT_TOLERANCE_EUR = 1e-6
_EXPORT_MIN_IMPORT_TIEBREAKER = 1e-6


# ---------------------------------------------------------------------------
# Strict input validation helpers
# ---------------------------------------------------------------------------


def _require_finite_float(value: Any, field: str) -> float:
    """Validate a finite numeric scalar, rejecting booleans, NaN, and Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field} must be finite, got {value!r}")
    return result


def _require_non_negative_float(value: Any, field: str) -> float:
    result = _require_finite_float(value, field)
    if result < 0.0:
        raise ValueError(f"{field} must be >= 0, got {result}")
    return result


def _require_positive_float(value: Any, field: str) -> float:
    result = _require_finite_float(value, field)
    if result <= 0.0:
        raise ValueError(f"{field} must be > 0, got {result}")
    return result


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be a bool, got {type(value).__name__}")
    return value


def _require_float_series(
    value: Any,
    field: str,
    *,
    non_negative: bool = False,
    expected_length: int | None = None,
) -> list[float]:
    """Validate a non-empty sequence of finite floats (rejecting bool/NaN/Inf)."""
    if not isinstance(value, (list, tuple)) or len(value) == 0:
        raise ValueError(f"{field} must be a non-empty sequence of numbers")
    out: list[float] = []
    for idx, item in enumerate(value):
        num = (
            _require_non_negative_float(item, f"{field}[{idx}]")
            if non_negative
            else _require_finite_float(item, f"{field}[{idx}]")
        )
        out.append(num)
    if expected_length is not None and len(out) != expected_length:
        raise ValueError(
            f"{field} length ({len(out)}) does not match expected length "
            f"({expected_length})"
        )
    return out


def validate_benchmark_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a benchmark scenario dictionary.

    Returns a new normalized dictionary without mutating the caller's input.
    """
    if not isinstance(scenario, dict):
        raise ValueError("scenario must be a dictionary")

    name = str(scenario.get("name", "custom"))
    dt_hours = _require_positive_float(scenario.get("dt_hours", 1.0), "dt_hours")

    demand_kw = _require_float_series(
        scenario.get("demand_kw"), "demand_kw", non_negative=True
    )
    horizon = len(demand_kw)
    pv_kw = _require_float_series(
        scenario.get("pv_kw"),
        "pv_kw",
        non_negative=True,
        expected_length=horizon,
    )
    import_prices = _require_float_series(
        scenario.get("import_prices_eur_per_kwh"),
        "import_prices_eur_per_kwh",
        non_negative=False,
        expected_length=horizon,
    )
    export_prices = _require_float_series(
        scenario.get("export_prices_eur_per_kwh"),
        "export_prices_eur_per_kwh",
        non_negative=False,
        expected_length=horizon,
    )

    raw_grid_import = scenario.get(
        "grid_import_limit_kw", scenario.get("grid_limit_kw")
    )
    if raw_grid_import is None:
        raise ValueError("grid_import_limit_kw (or grid_limit_kw) is required")
    grid_import_limit_kw = _require_non_negative_float(
        raw_grid_import, "grid_import_limit_kw"
    )
    raw_grid_export = scenario.get("grid_export_limit_kw", grid_import_limit_kw)
    grid_export_limit_kw = _require_non_negative_float(
        raw_grid_export, "grid_export_limit_kw"
    )

    raw_battery = scenario.get("battery")
    if raw_battery is None:
        battery_norm: dict[str, float] = {
            "capacity_kwh": 0.0,
            "max_charge_kw": 0.0,
            "max_discharge_kw": 0.0,
            "soc_min": 0.0,
            "soc_max": 0.0,
            "soc_initial": 0.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
        }
    else:
        if not isinstance(raw_battery, dict):
            raise ValueError("battery must be a dictionary or None")
        capacity_kwh = _require_non_negative_float(
            raw_battery.get("capacity_kwh", 0.0), "battery.capacity_kwh"
        )
        max_charge_kw = _require_non_negative_float(
            raw_battery.get("max_charge_kw", 0.0), "battery.max_charge_kw"
        )
        max_discharge_kw = _require_non_negative_float(
            raw_battery.get("max_discharge_kw", max_charge_kw),
            "battery.max_discharge_kw",
        )
        charge_eff = _require_positive_float(
            raw_battery.get("charge_efficiency", 0.95), "battery.charge_efficiency"
        )
        discharge_eff = _require_positive_float(
            raw_battery.get("discharge_efficiency", 0.95),
            "battery.discharge_efficiency",
        )
        if charge_eff > 1.0:
            raise ValueError(
                f"battery.charge_efficiency must be <= 1, got {charge_eff}"
            )
        if discharge_eff > 1.0:
            raise ValueError(
                f"battery.discharge_efficiency must be <= 1, got {discharge_eff}"
            )
        if capacity_kwh == 0.0:
            soc_min = 0.0
            soc_max = 0.0
            soc_initial = 0.0
            max_charge_kw = 0.0
            max_discharge_kw = 0.0
        else:
            soc_min = _require_non_negative_float(
                raw_battery.get("soc_min", 0.1), "battery.soc_min"
            )
            soc_max = _require_non_negative_float(
                raw_battery.get("soc_max", 0.9), "battery.soc_max"
            )
            if soc_max > 1.0:
                raise ValueError(f"battery.soc_max must be <= 1, got {soc_max}")
            if soc_min > soc_max:
                raise ValueError(
                    f"battery.soc_min ({soc_min}) must be <= battery.soc_max ({soc_max})"
                )
            default_init = 0.5 * (soc_min + soc_max)
            soc_initial = _require_non_negative_float(
                raw_battery.get("soc_initial", default_init), "battery.soc_initial"
            )
            if soc_initial < soc_min or soc_initial > soc_max:
                raise ValueError(
                    f"battery.soc_initial ({soc_initial}) must be within "
                    f"[{soc_min}, {soc_max}]"
                )
        battery_norm = {
            "capacity_kwh": capacity_kwh,
            "max_charge_kw": max_charge_kw,
            "max_discharge_kw": max_discharge_kw,
            "soc_min": soc_min,
            "soc_max": soc_max,
            "soc_initial": soc_initial,
            "charge_efficiency": charge_eff,
            "discharge_efficiency": discharge_eff,
        }

    raw_native = scenario.get("native_conventions", {})
    if not isinstance(raw_native, dict):
        raise ValueError("native_conventions must be a dictionary")
    standing_loss = _require_non_negative_float(
        raw_native.get("standing_loss_per_hour", 0.001),
        "native_conventions.standing_loss_per_hour",
    )
    if standing_loss >= 1.0:
        raise ValueError(
            f"native_conventions.standing_loss_per_hour must be < 1, got {standing_loss}"
        )
    degradation_cost = _require_non_negative_float(
        raw_native.get("degradation_cost_eur_per_kwh", 0.02),
        "native_conventions.degradation_cost_eur_per_kwh",
    )
    demand_charge = _require_non_negative_float(
        raw_native.get("demand_charge_eur_per_kw", 0.0),
        "native_conventions.demand_charge_eur_per_kw",
    )
    allow_pv_curtailment_native = _require_bool(
        raw_native.get("allow_pv_curtailment_native", False),
        "native_conventions.allow_pv_curtailment_native",
    )

    return {
        "name": name,
        "horizon_steps": horizon,
        "dt_hours": dt_hours,
        "demand_kw": demand_kw,
        "pv_kw": pv_kw,
        "import_prices_eur_per_kwh": import_prices,
        "export_prices_eur_per_kwh": export_prices,
        "grid_import_limit_kw": grid_import_limit_kw,
        "grid_export_limit_kw": grid_export_limit_kw,
        "battery": battery_norm,
        "native_conventions": {
            "standing_loss_per_hour": standing_loss,
            "degradation_cost_eur_per_kwh": degradation_cost,
            "demand_charge_eur_per_kw": demand_charge,
            "allow_pv_curtailment_native": allow_pv_curtailment_native,
        },
    }


# ---------------------------------------------------------------------------
# Canonical reference benchmark scenarios
# ---------------------------------------------------------------------------


def build_annual_rs1_8760h_scenario() -> dict[str, Any]:
    """Build deterministic 8,760 h RS-1 annual office site scenario.

    Aligned with ``docs/research/platform/ems-scope-and-comparison-plan.md`` §2.5:
    - Annual building load scaled to ~600 MWh/yr (office weekday/weekend + seasonal)
    - 200 kWp NL PV profile (~190 MWh/yr, bell-shaped diurnal + seasonal envelope)
    - 250 kWh / 125 kW BESS (SoC 10-90%, eta_c = eta_d = 0.95)
    - 150 kW grid import/export connection limit
    - Dynamic NL-style hourly day-ahead tariff with midday solar dip
    """
    hours = 8760
    demand_kw: list[float] = []
    pv_kw: list[float] = []
    import_prices: list[float] = []
    export_prices: list[float] = []

    for h in range(hours):
        day = h // 24
        hour_of_day = h % 24
        day_of_week = day % 7
        is_weekend = day_of_week >= 5

        # Seasonal factor: winter load slightly higher, summer PV much higher
        season_angle = 2.0 * math.pi * (day - 172) / 365.0
        summer_factor = 0.5 * (1.0 + math.cos(season_angle))  # 0 in winter, 1 in summer

        # Office building load profile (mean ~68.5 kW -> ~600 MWh/yr)
        if is_weekend:
            diurnal = 0.42 + 0.14 * max(
                0.0, math.sin(math.pi * (hour_of_day - 7) / 12.0)
            )
        else:
            if 7 <= hour_of_day <= 18:
                diurnal = 0.72 + 0.62 * math.sin(math.pi * (hour_of_day - 6) / 13.0)
            elif 19 <= hour_of_day <= 21:
                diurnal = 0.58
            else:
                diurnal = 0.36
        seasonal_load = 1.08 - 0.14 * summer_factor
        load_val = round(74.0 * diurnal * seasonal_load, 4)
        demand_kw.append(load_val)

        # 200 kWp PV profile with deterministic weather modulation
        sunrise = 8.0 - 2.5 * summer_factor
        sunset = 16.5 + 4.0 * summer_factor
        if sunrise < hour_of_day < sunset:
            solar_sin = max(
                0.0, math.sin(math.pi * (hour_of_day - sunrise) / (sunset - sunrise))
            )
            cloud_factor = 0.72 + 0.28 * math.sin(0.37 * day + 0.19 * hour_of_day)
            pv_peak = 55.0 + 135.0 * summer_factor
            pv_val = round(pv_peak * (solar_sin**1.3) * cloud_factor, 4)
        else:
            pv_val = 0.0
        pv_kw.append(pv_val)

        # NL-style hourly day-ahead tariff (EUR/kWh)
        base_price = 0.14 + 0.05 * (1.0 - summer_factor)
        morning_peak = 0.09 * math.exp(-0.5 * ((hour_of_day - 8.5) / 1.8) ** 2)
        evening_peak = 0.14 * math.exp(-0.5 * ((hour_of_day - 19.0) / 2.2) ** 2)
        midday_dip = (0.06 + 0.07 * summer_factor) * math.exp(
            -0.5 * ((hour_of_day - 13.0) / 2.3) ** 2
        )
        imp_p = round(base_price + morning_peak + evening_peak - midday_dip, 4)
        exp_p = round(max(0.01, imp_p - 0.08), 4)
        import_prices.append(imp_p)
        export_prices.append(exp_p)

    return validate_benchmark_scenario(
        {
            "name": "annual_rs1_8760h",
            "dt_hours": 1.0,
            "demand_kw": demand_kw,
            "pv_kw": pv_kw,
            "import_prices_eur_per_kwh": import_prices,
            "export_prices_eur_per_kwh": export_prices,
            "grid_import_limit_kw": 150.0,
            "grid_export_limit_kw": 150.0,
            "battery": {
                "capacity_kwh": 250.0,
                "max_charge_kw": 125.0,
                "max_discharge_kw": 125.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_initial": 0.5,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
            },
            "native_conventions": {
                "standing_loss_per_hour": 0.0005,
                "degradation_cost_eur_per_kwh": 0.02,
                "demand_charge_eur_per_kw": 12.0,
                "allow_pv_curtailment_native": False,
            },
        }
    )


def build_reference_scenarios() -> dict[str, dict[str, Any]]:
    """Return the three canonical multi-horizon reference benchmark scenarios.

    1. ``reference_office_24h``:
       Exact match to ``backend/scripts/compare_dispatch_copies.py`` (24 h).
    2. ``weekly_tou_high_pv_168h``:
       7-day commercial office with weekday/weekend load, strong PV surplus,
       and ToU/dynamic NL day-ahead prices (168 h).
    3. ``peak_demand_negative_epex_24h``:
       24 h stress site with sharp demand peaks, negative midday EPEX prices
       (both import and export negative), and binding monthly demand charge.
    """
    # 1. Canonical 24h reference office (matches compare_dispatch_copies.py)
    ref_24h = validate_benchmark_scenario(
        {
            "name": "reference_office_24h",
            "dt_hours": 1.0,
            "demand_kw": [5.0] * 6 + [9.0] * 6 + [4.0] * 6 + [8.0] * 6,
            "pv_kw": [0.0] * 6 + [1.0] * 4 + [7.0] * 8 + [0.0] * 6,
            "import_prices_eur_per_kwh": (
                [0.12] * 6 + [0.34] * 6 + [0.08] * 6 + [0.28] * 6
            ),
            "export_prices_eur_per_kwh": [0.05] * 24,
            "grid_import_limit_kw": 10.0,
            "grid_export_limit_kw": 10.0,
            "battery": {
                "capacity_kwh": 18.0,
                "max_charge_kw": 4.0,
                "max_discharge_kw": 4.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_initial": 0.5,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
            },
            "native_conventions": {
                "standing_loss_per_hour": 0.001,
                "degradation_cost_eur_per_kwh": 0.02,
                "demand_charge_eur_per_kw": 0.40,
                "allow_pv_curtailment_native": False,
            },
        }
    )

    # 2. 168h weekly ToU + high-PV surplus site (RS-1 commercial scale)
    wk_demand: list[float] = []
    wk_pv: list[float] = []
    wk_imp: list[float] = []
    wk_exp: list[float] = []
    cloud_by_day = (1.00, 0.92, 0.45, 0.98, 0.85, 1.00, 0.65)
    for d in range(7):
        is_weekend = d >= 5
        cloud = cloud_by_day[d]
        for h in range(24):
            if is_weekend:
                base_d = 28.0 + 10.0 * max(0.0, math.sin(math.pi * (h - 8) / 11.0))
            elif 7 <= h <= 18:
                base_d = 52.0 + 48.0 * math.sin(math.pi * (h - 6) / 13.0)
            elif 19 <= h <= 21:
                base_d = 46.0
            else:
                base_d = 24.0
            wk_demand.append(round(base_d, 3))

            if 6 <= h <= 19:
                pv_shape = max(0.0, math.sin(math.pi * (h - 6) / 13.0)) ** 1.25
                pv_val = 165.0 * cloud * pv_shape
            else:
                pv_val = 0.0
            wk_pv.append(round(pv_val, 3))

            if 0 <= h < 6:
                imp = 0.11 if not is_weekend else 0.09
            elif 7 <= h <= 10:
                imp = 0.29 if not is_weekend else 0.19
            elif 11 <= h <= 15:
                imp = 0.06 if cloud > 0.7 else 0.13
            elif 17 <= h <= 21:
                imp = 0.36 if not is_weekend else 0.24
            else:
                imp = 0.16
            exp = round(max(0.02, min(0.08, imp - 0.06)), 4)
            wk_imp.append(round(imp, 4))
            wk_exp.append(exp)

    wk_168h = validate_benchmark_scenario(
        {
            "name": "weekly_tou_high_pv_168h",
            "dt_hours": 1.0,
            "demand_kw": wk_demand,
            "pv_kw": wk_pv,
            "import_prices_eur_per_kwh": wk_imp,
            "export_prices_eur_per_kwh": wk_exp,
            "grid_import_limit_kw": 150.0,
            "grid_export_limit_kw": 150.0,
            "battery": {
                "capacity_kwh": 250.0,
                "max_charge_kw": 125.0,
                "max_discharge_kw": 125.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_initial": 0.5,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
            },
            "native_conventions": {
                "standing_loss_per_hour": 0.0005,
                "degradation_cost_eur_per_kwh": 0.025,
                "demand_charge_eur_per_kw": 2.80,
                "allow_pv_curtailment_native": False,
            },
        }
    )

    # 3. 24h peak-demand-charge + negative-EPEX stress site
    stress_demand = [
        22.0,
        20.0,
        19.0,
        20.0,
        24.0,
        32.0,
        54.0,
        72.0,
        78.0,
        62.0,
        40.0,
        28.0,
        25.0,
        26.0,
        30.0,
        42.0,
        66.0,
        82.0,
        85.0,
        76.0,
        58.0,
        44.0,
        32.0,
        26.0,
    ]
    stress_pv = [
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        2.0,
        10.0,
        24.0,
        45.0,
        68.0,
        86.0,
        95.0,
        98.0,
        94.0,
        82.0,
        58.0,
        32.0,
        12.0,
        2.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]
    stress_import = [
        0.10,
        0.09,
        0.08,
        0.09,
        0.11,
        0.16,
        0.26,
        0.34,
        0.32,
        0.18,
        0.02,
        -0.03,
        -0.05,
        -0.04,
        -0.01,
        0.12,
        0.28,
        0.42,
        0.44,
        0.38,
        0.26,
        0.18,
        0.14,
        0.11,
    ]
    stress_export = [
        0.04,
        0.04,
        0.03,
        0.04,
        0.04,
        0.05,
        0.06,
        0.06,
        0.06,
        0.05,
        0.00,
        -0.05,
        -0.07,
        -0.06,
        -0.03,
        0.04,
        0.06,
        0.07,
        0.07,
        0.06,
        0.05,
        0.05,
        0.04,
        0.04,
    ]
    stress_24h = validate_benchmark_scenario(
        {
            "name": "peak_demand_negative_epex_24h",
            "dt_hours": 1.0,
            "demand_kw": stress_demand,
            "pv_kw": stress_pv,
            "import_prices_eur_per_kwh": stress_import,
            "export_prices_eur_per_kwh": stress_export,
            "grid_import_limit_kw": 80.0,
            "grid_export_limit_kw": 80.0,
            "battery": {
                "capacity_kwh": 120.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_initial": 0.5,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
            },
            "native_conventions": {
                "standing_loss_per_hour": 0.001,
                "degradation_cost_eur_per_kwh": 0.03,
                "demand_charge_eur_per_kw": 4.0,
                "allow_pv_curtailment_native": True,
            },
        }
    )

    return {
        "reference_office_24h": ref_24h,
        "weekly_tou_high_pv_168h": wk_168h,
        "peak_demand_negative_epex_24h": stress_24h,
    }


def get_reference_scenario(name: str) -> dict[str, Any]:
    """Fetch a named reference benchmark scenario (including ``annual_rs1_8760h``)."""
    if name == "annual_rs1_8760h":
        return build_annual_rs1_8760h_scenario()
    scenarios = build_reference_scenarios()
    if name not in scenarios:
        valid = sorted([*scenarios.keys(), "annual_rs1_8760h"])
        raise ValueError(f"Unknown reference scenario {name!r}; valid: {valid}")
    return scenarios[name]


# ---------------------------------------------------------------------------
# Schedule evaluator (exact energy balance, SoC recurrence, KPIs)
# ---------------------------------------------------------------------------


def _battery_bounds_kwh(battery: dict[str, float]) -> tuple[float, float, float, bool]:
    cap = battery["capacity_kwh"]
    has_storage = cap > 0.0 and (
        battery["max_charge_kw"] > 0.0 or battery["max_discharge_kw"] > 0.0
    )
    if not has_storage:
        return 0.0, 0.0, 0.0, False
    return (
        cap * battery["soc_min"],
        cap * battery["soc_max"],
        cap * battery["soc_initial"],
        True,
    )


def evaluate_dispatch_schedule(
    payload: dict[str, Any],
    *,
    charge_variable_cost_eur_per_kwh: float | None = None,
    discharge_variable_cost_eur_per_kwh: float | None = None,
) -> dict[str, Any]:
    """Verify residuals, constraint satisfaction, and KPIs for any dispatch schedule."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dictionary")
    scenario = validate_benchmark_scenario(payload["scenario"])
    schedule = payload.get("schedule")
    if not isinstance(schedule, dict):
        raise ValueError("payload['schedule'] must be a dictionary")

    horizon = int(scenario["horizon_steps"])
    dt = float(scenario["dt_hours"])
    demand: list[float] = scenario["demand_kw"]
    pv: list[float] = scenario["pv_kw"]
    c_imp: list[float] = scenario["import_prices_eur_per_kwh"]
    c_exp: list[float] = scenario["export_prices_eur_per_kwh"]
    g_imp_lim = float(scenario["grid_import_limit_kw"])
    g_exp_lim = float(scenario["grid_export_limit_kw"])
    bat: dict[str, float] = scenario["battery"]
    soc_min_kwh, soc_max_kwh, soc_init_kwh, has_storage = _battery_bounds_kwh(bat)

    gi = _require_float_series(
        schedule.get("grid_import_kw"),
        "schedule.grid_import_kw",
        expected_length=horizon,
    )
    ge = _require_float_series(
        schedule.get("grid_export_kw"),
        "schedule.grid_export_kw",
        expected_length=horizon,
    )
    bc = _require_float_series(
        schedule.get("battery_charge_kw"),
        "schedule.battery_charge_kw",
        expected_length=horizon,
    )
    bd = _require_float_series(
        schedule.get("battery_discharge_kw"),
        "schedule.battery_discharge_kw",
        expected_length=horizon,
    )
    soc = _require_float_series(
        schedule.get("soc_kwh"), "schedule.soc_kwh", expected_length=horizon
    )
    raw_curt = schedule.get("pv_curtail_kw")
    curt = (
        [0.0] * horizon
        if raw_curt is None
        else _require_float_series(
            raw_curt, "schedule.pv_curtail_kw", expected_length=horizon
        )
    )

    standing_loss = _require_non_negative_float(
        payload.get("standing_loss_per_hour", 0.0), "standing_loss_per_hour"
    )
    if standing_loss >= 1.0:
        raise ValueError(f"standing_loss_per_hour must be < 1, got {standing_loss}")
    fixed_loss_kw = _require_non_negative_float(
        payload.get("fixed_loss_kw", 0.0), "fixed_loss_kw"
    )
    degradation_cost = _require_non_negative_float(
        payload.get("degradation_cost_eur_per_kwh", 0.0),
        "degradation_cost_eur_per_kwh",
    )
    raw_charge_var_cost = (
        charge_variable_cost_eur_per_kwh
        if charge_variable_cost_eur_per_kwh is not None
        else payload.get("charge_variable_cost_eur_per_kwh")
    )
    raw_discharge_var_cost = (
        discharge_variable_cost_eur_per_kwh
        if discharge_variable_cost_eur_per_kwh is not None
        else payload.get("discharge_variable_cost_eur_per_kwh")
    )
    c_ch = (
        0.5 * degradation_cost
        if raw_charge_var_cost is None
        else _require_non_negative_float(
            raw_charge_var_cost, "charge_variable_cost_eur_per_kwh"
        )
    )
    c_dis = (
        0.5 * degradation_cost
        if raw_discharge_var_cost is None
        else _require_non_negative_float(
            raw_discharge_var_cost, "discharge_variable_cost_eur_per_kwh"
        )
    )
    demand_charge = _require_non_negative_float(
        payload.get("demand_charge_eur_per_kw", 0.0), "demand_charge_eur_per_kw"
    )
    cyclic_soc = _require_bool(payload.get("cyclic_soc", False), "cyclic_soc")
    cyclic_mode = str(payload.get("cyclic_mode", "fixed_terminal"))
    if cyclic_mode not in {"fixed_terminal", "periodic_wrap"}:
        raise ValueError(f"Unsupported cyclic_mode {cyclic_mode!r}")

    decay = (1.0 - standing_loss) ** dt
    eta_c = bat["charge_efficiency"]
    eta_d = bat["discharge_efficiency"]

    max_bal_err = 0.0
    max_soc_err = 0.0
    max_bound_viol = 0.0
    max_sim_grid = 0.0
    max_sim_bat = 0.0

    prev_soc = (
        soc[-1] if (cyclic_soc and cyclic_mode == "periodic_wrap") else soc_init_kwh
    )
    for t in range(horizon):
        bal_err = abs(pv[t] - curt[t] + gi[t] - ge[t] + bd[t] - bc[t] - demand[t])
        if bal_err > max_bal_err:
            max_bal_err = bal_err

        if has_storage:
            expected_soc = (
                decay * prev_soc
                - fixed_loss_kw * dt
                + eta_c * dt * bc[t]
                - (dt / eta_d) * bd[t]
            )
            soc_err = abs(soc[t] - expected_soc)
        else:
            soc_err = abs(soc[t])
        if soc_err > max_soc_err:
            max_soc_err = soc_err
        prev_soc = soc[t]

        step_viol = max(
            0.0,
            -gi[t],
            gi[t] - g_imp_lim,
            -ge[t],
            ge[t] - g_exp_lim,
            -bc[t],
            bc[t] - bat["max_charge_kw"],
            -bd[t],
            bd[t] - bat["max_discharge_kw"],
            -curt[t],
            curt[t] - pv[t],
            soc_min_kwh - soc[t],
            soc[t] - soc_max_kwh,
        )
        if step_viol > max_bound_viol:
            max_bound_viol = step_viol

        sim_grid = min(max(0.0, gi[t]), max(0.0, ge[t]))
        if sim_grid > max_sim_grid:
            max_sim_grid = sim_grid
        sim_bat = min(max(0.0, bc[t]), max(0.0, bd[t]))
        if sim_bat > max_sim_bat:
            max_sim_bat = sim_bat

    terminal_soc_err = 0.0
    if has_storage and cyclic_soc and cyclic_mode == "fixed_terminal":
        terminal_soc_err = abs(soc[-1] - soc_init_kwh)

    energy_cost_eur = math.fsum(
        dt * (gi[t] * c_imp[t] - ge[t] * c_exp[t]) for t in range(horizon)
    )
    peak_import_kw = max(gi)
    peak_export_kw = max(ge)
    demand_charge_cost_eur = demand_charge * peak_import_kw
    throughput_kwh = math.fsum(dt * 0.5 * (bc[t] + bd[t]) for t in range(horizon))
    degradation_cost_eur = math.fsum(
        dt * (c_ch * bc[t] + c_dis * bd[t]) for t in range(horizon)
    )
    total_cost_eur = energy_cost_eur + demand_charge_cost_eur + degradation_cost_eur

    total_import_kwh = math.fsum(dt * gi[t] for t in range(horizon))
    total_export_kwh = math.fsum(dt * ge[t] for t in range(horizon))
    total_pv_kwh = math.fsum(dt * pv[t] for t in range(horizon))
    total_pv_curtailed_kwh = math.fsum(dt * curt[t] for t in range(horizon))
    total_demand_kwh = math.fsum(dt * demand[t] for t in range(horizon))

    self_consumption_ratio = (
        (total_pv_kwh - total_export_kwh - total_pv_curtailed_kwh) / total_pv_kwh
        if total_pv_kwh > 0.0
        else 0.0
    )
    self_sufficiency_ratio = (
        (total_demand_kwh - total_import_kwh) / total_demand_kwh
        if total_demand_kwh > 0.0
        else 0.0
    )
    battery_cycles = (
        throughput_kwh / bat["capacity_kwh"] if bat["capacity_kwh"] > 0.0 else 0.0
    )

    feasible = (
        max(max_bal_err, max_soc_err, max_bound_viol, terminal_soc_err)
        <= _RESIDUAL_TOLERANCE
    )

    return {
        "feasible": feasible,
        "kpis": {
            "energy_cost_eur": energy_cost_eur,
            "demand_charge_cost_eur": demand_charge_cost_eur,
            "degradation_cost_eur": degradation_cost_eur,
            "total_cost_eur": total_cost_eur,
            "peak_import_kw": peak_import_kw,
            "peak_export_kw": peak_export_kw,
            "total_import_kwh": total_import_kwh,
            "total_export_kwh": total_export_kwh,
            "total_pv_kwh": total_pv_kwh,
            "total_pv_curtailed_kwh": total_pv_curtailed_kwh,
            "total_demand_kwh": total_demand_kwh,
            "self_consumption_ratio": self_consumption_ratio,
            "self_sufficiency_ratio": self_sufficiency_ratio,
            "battery_throughput_kwh": throughput_kwh,
            "battery_cycles": battery_cycles,
            "initial_soc_kwh": soc_init_kwh,
            "terminal_soc_kwh": soc[-1],
        },
        "residuals": {
            "max_balance_residual_kw": max_bal_err,
            "max_soc_residual_kwh": max_soc_err,
            "max_bound_violation": max_bound_viol,
            "terminal_soc_residual_kwh": terminal_soc_err,
            "max_simultaneous_grid_kw": max_sim_grid,
            "max_simultaneous_battery_kw": max_sim_bat,
        },
    }


def _solve_sparse_lp(
    c: np.ndarray,
    a_eq_triplets: tuple[list[int], list[int], list[float], int],
    b_eq: np.ndarray,
    bounds: list[tuple[float, float]],
    a_ub_triplets: tuple[list[int], list[int], list[float], int] | None = None,
    b_ub: np.ndarray | None = None,
    integrality: np.ndarray | None = None,
) -> tuple[str, np.ndarray | None, float | None, str]:
    """Solve a sparse LP (or MILP when ``integrality`` is given) with SciPy HiGHS."""
    n_vars = len(c)
    eq_rows, eq_cols, eq_vals, n_eq = a_eq_triplets
    a_eq = csc_matrix((eq_vals, (eq_rows, eq_cols)), shape=(n_eq, n_vars))

    a_ub = None
    if a_ub_triplets is not None and b_ub is not None:
        ub_rows, ub_cols, ub_vals, n_ub = a_ub_triplets
        a_ub = csc_matrix((ub_vals, (ub_rows, ub_cols)), shape=(n_ub, n_vars))

    res = _scipy_linprog(
        c,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
        integrality=integrality,
    )
    if res.status == 0 and res.x is not None:
        return (
            "optimal",
            np.asarray(res.x, dtype=float),
            float(res.fun),
            str(res.message),
        )
    status = "infeasible" if res.status in (2, 3) else "error"
    return status, None, None, str(res.message)


def _format_lp_result(
    *,
    tool: str,
    mode: str,
    status: str,
    solver_message: str,
    objective_value: float | None,
    scenario: dict[str, Any],
    schedule: dict[str, list[float]] | None,
    conventions: dict[str, Any],
    model_stats: dict[str, Any],
    include_schedule: bool,
    charge_variable_cost_eur_per_kwh: float | None = None,
    discharge_variable_cost_eur_per_kwh: float | None = None,
) -> dict[str, Any]:
    if status != "optimal" or schedule is None:
        return {
            "tool": tool,
            "mode": mode,
            "status": status,
            "solver_message": solver_message,
            "feasible": False,
            "objective_value": None,
            "kpis": None,
            "residuals": None,
            "conventions": conventions,
            "model_stats": model_stats,
        }

    eval_out = evaluate_dispatch_schedule(
        {
            "scenario": scenario,
            "schedule": schedule,
            "standing_loss_per_hour": conventions.get("standing_loss_per_hour", 0.0),
            "fixed_loss_kw": conventions.get("fixed_loss_kw", 0.0),
            "degradation_cost_eur_per_kwh": conventions.get(
                "degradation_cost_eur_per_kwh", 0.0
            ),
            "demand_charge_eur_per_kw": conventions.get(
                "demand_charge_eur_per_kw", 0.0
            ),
            "cyclic_soc": conventions.get("cyclic_soc", False),
            "cyclic_mode": conventions.get("cyclic_mode", "fixed_terminal"),
        },
        charge_variable_cost_eur_per_kwh=charge_variable_cost_eur_per_kwh,
        discharge_variable_cost_eur_per_kwh=discharge_variable_cost_eur_per_kwh,
    )
    result: dict[str, Any] = {
        "tool": tool,
        "mode": mode,
        "status": status,
        "solver_message": solver_message,
        "feasible": eval_out["feasible"],
        "objective_value": objective_value,
        "kpis": eval_out["kpis"],
        "residuals": eval_out["residuals"],
        "conventions": conventions,
        "model_stats": model_stats,
    }
    if include_schedule:
        result["schedule"] = schedule
    return result


# ---------------------------------------------------------------------------
# 1. ezcross-ems sparse LP reference formulation
# ---------------------------------------------------------------------------


def solve_ezcross_reference_lp(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve the ``ezcross-ems`` sparse LP formulation (cost-min or export-min).

    Variables per step ``t``: ``[gi, ge, bc, bd, soc]`` (total ``5*H``).
    - ``objective_mode="cost_min"`` matches ``backend/app/.../milp.py`` (``solve_milp``).
    - ``objective_mode="export_min"`` matches ``ezcross_engine/algorithms/milp.py``
      (``MILPDispatch`` TROEF objective ``min sum(1.0*ge + 1e-6*gi)``).
    - ``exclusive_flows=True`` adds ``2*H`` binaries forbidding simultaneous
      import/export and charge/discharge, the complementarity ``solve_milp``
      enforces. The plain LP may charge and discharge in the same step to burn
      surplus through round-trip losses when export prices are negative, which a
      single battery inverter cannot do.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dictionary")
    scenario = validate_benchmark_scenario(payload["scenario"])
    objective_mode = str(payload.get("objective_mode", "cost_min"))
    if objective_mode not in {"cost_min", "export_min"}:
        raise ValueError(
            f"objective_mode must be 'cost_min' or 'export_min', got {objective_mode!r}"
        )
    cyclic_soc = _require_bool(payload.get("cyclic_soc", False), "cyclic_soc")
    exclusive_flows = _require_bool(
        payload.get("exclusive_flows", False), "exclusive_flows"
    )
    include_schedule = _require_bool(
        payload.get("include_schedule", False), "include_schedule"
    )

    H = int(scenario["horizon_steps"])
    dt = float(scenario["dt_hours"])
    demand: list[float] = scenario["demand_kw"]
    pv: list[float] = scenario["pv_kw"]
    c_imp: list[float] = scenario["import_prices_eur_per_kwh"]
    c_exp: list[float] = scenario["export_prices_eur_per_kwh"]
    g_imp_lim = float(scenario["grid_import_limit_kw"])
    g_exp_lim = float(scenario["grid_export_limit_kw"])
    bat: dict[str, float] = scenario["battery"]
    soc_min_kwh, soc_max_kwh, soc_init_kwh, has_storage = _battery_bounds_kwh(bat)

    n_vars = 5 * H
    c = np.zeros(n_vars, dtype=float)
    bounds: list[tuple[float, float]] = []

    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_vals: list[float] = []
    n_eq = 2 * H + (1 if (cyclic_soc and has_storage) else 0)
    b_eq = np.zeros(n_eq, dtype=float)

    eta_c = bat["charge_efficiency"]
    eta_d = bat["discharge_efficiency"]

    for t in range(H):
        base = 5 * t
        gi_i, ge_i, bc_i, bd_i, soc_i = base, base + 1, base + 2, base + 3, base + 4
        if objective_mode == "cost_min":
            c[gi_i] = dt * c_imp[t]
            c[ge_i] = -dt * c_exp[t]
        else:
            c[ge_i] = 1.0
            c[gi_i] = _EXPORT_MIN_IMPORT_TIEBREAKER

        bounds.append((0.0, g_imp_lim))
        bounds.append((0.0, g_exp_lim))
        bounds.append((0.0, bat["max_charge_kw"] if has_storage else 0.0))
        bounds.append((0.0, bat["max_discharge_kw"] if has_storage else 0.0))
        bounds.append((soc_min_kwh, soc_max_kwh))

        # Row t: gi - ge + bd - bc = demand - pv
        eq_rows.extend((t, t, t, t))
        eq_cols.extend((gi_i, ge_i, bd_i, bc_i))
        eq_vals.extend((1.0, -1.0, 1.0, -1.0))
        b_eq[t] = demand[t] - pv[t]

        # Row H + t: soc[t] - soc[t-1] - eta_c*dt*bc[t] + (dt/eta_d)*bd[t] = 0
        row_soc = H + t
        if has_storage:
            eq_rows.extend((row_soc, row_soc, row_soc))
            eq_cols.extend((soc_i, bc_i, bd_i))
            eq_vals.extend((1.0, -eta_c * dt, dt / eta_d))
            if t == 0:
                b_eq[row_soc] = soc_init_kwh
            else:
                eq_rows.append(row_soc)
                eq_cols.append(5 * (t - 1) + 4)
                eq_vals.append(-1.0)
                b_eq[row_soc] = 0.0
        else:
            eq_rows.append(row_soc)
            eq_cols.append(soc_i)
            eq_vals.append(1.0)
            b_eq[row_soc] = 0.0

    if cyclic_soc and has_storage:
        row_term = 2 * H
        eq_rows.append(row_term)
        eq_cols.append(5 * (H - 1) + 4)
        eq_vals.append(1.0)
        b_eq[row_term] = soc_init_kwh

    integrality: np.ndarray | None = None
    ub_triplets: tuple[list[int], list[int], list[float], int] | None = None
    b_ub: np.ndarray | None = None
    n_ub = 0
    if exclusive_flows:
        # Binaries y_grid[t] at 5H + 2t and y_bat[t] at 5H + 2t + 1; big-M = bound.
        n_ub = 4 * H
        c = np.concatenate((c, np.zeros(2 * H, dtype=float)))
        bounds = bounds + [(0.0, 1.0)] * (2 * H)
        integrality = np.concatenate(
            (np.zeros(n_vars, dtype=np.int8), np.ones(2 * H, dtype=np.int8))
        )
        ub_rows: list[int] = []
        ub_cols: list[int] = []
        ub_vals: list[float] = []
        b_ub = np.zeros(n_ub, dtype=float)
        for t in range(H):
            for k, (on_i, off_i) in enumerate(((0, 1), (2, 3))):
                y_i = n_vars + 2 * t + k
                row = 4 * t + 2 * k
                on_cap = bounds[5 * t + on_i][1]
                off_cap = bounds[5 * t + off_i][1]
                # on - on_cap * y <= 0
                ub_rows.extend((row, row))
                ub_cols.extend((5 * t + on_i, y_i))
                ub_vals.extend((1.0, -on_cap))
                # off + off_cap * y <= off_cap
                ub_rows.extend((row + 1, row + 1))
                ub_cols.extend((5 * t + off_i, y_i))
                ub_vals.extend((1.0, off_cap))
                b_ub[row + 1] = off_cap
        ub_triplets = (ub_rows, ub_cols, ub_vals, n_ub)

    status, x, obj_val, msg = _solve_sparse_lp(
        c,
        (eq_rows, eq_cols, eq_vals, n_eq),
        b_eq,
        bounds,
        ub_triplets,
        b_ub,
        integrality,
    )
    schedule: dict[str, list[float]] | None = None
    if x is not None:
        schedule = {
            "grid_import_kw": [max(0.0, float(x[5 * t])) for t in range(H)],
            "grid_export_kw": [max(0.0, float(x[5 * t + 1])) for t in range(H)],
            "battery_charge_kw": [max(0.0, float(x[5 * t + 2])) for t in range(H)],
            "battery_discharge_kw": [max(0.0, float(x[5 * t + 3])) for t in range(H)],
            "soc_kwh": [float(x[5 * t + 4]) for t in range(H)],
        }

    return _format_lp_result(
        tool="ezcross_ems_lp",
        mode=str(payload.get("mode", objective_mode)),
        status=status,
        solver_message=msg,
        objective_value=obj_val,
        scenario=scenario,
        schedule=schedule,
        conventions={
            "objective_mode": objective_mode,
            "cyclic_soc": cyclic_soc,
            "cyclic_mode": "fixed_terminal",
            "standing_loss_per_hour": 0.0,
            "degradation_cost_eur_per_kwh": 0.0,
            "demand_charge_eur_per_kw": 0.0,
            "allow_pv_curtailment": False,
            "exclusive_flows": exclusive_flows,
        },
        model_stats={
            "formulation": (
                "ezcross-ems sparse MILP (5*H vars + 2*H binaries)"
                if exclusive_flows
                else "ezcross-ems sparse LP (5*H vars)"
            ),
            "n_variables": len(c),
            "n_eq_constraints": n_eq,
            "n_ub_constraints": n_ub,
        },
        include_schedule=include_schedule,
    )


# ---------------------------------------------------------------------------
# 2. PyPSA StorageUnit reference LP formulation (Brown et al. 2018)
# ---------------------------------------------------------------------------


def solve_pypsa_reference_lp(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve an independent PyPSA ``StorageUnit`` + ``Bus`` LP formulation.

    Follows PyPSA (Brown et al. 2018; PyPSA linopy ``StorageUnit`` equations):
    - Bus balance: ``gen_import[t] - gen_export[t] + su_p_dispatch[t]
      - su_p_store[t] = demand[t] - pv[t]``
    - StorageUnit SoC recurrence with compounded ``standing_loss``:
      ``su_soc[t] = (1 - standing_loss)^dt * su_soc[t-1]
                    + eta_store * dt * su_p_store[t]
                    - (dt / eta_dispatch) * su_p_dispatch[t]``
    - ``cyclic_state_of_charge=True`` supports:
      - ``cyclic_mode="fixed_terminal"``: pinned ``E[-1] = E_init`` and ``E[H-1] = E_init``
      - ``cyclic_mode="periodic_wrap"``: PyPSA's native periodic wrap
        ``E[0] = (1 - standing_loss)^dt * E[H-1] + ...`` (optimal periodic start SoC).
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dictionary")
    scenario = validate_benchmark_scenario(payload["scenario"])

    cyclic_soc = _require_bool(
        payload.get("cyclic_state_of_charge", False), "cyclic_state_of_charge"
    )
    cyclic_mode = str(payload.get("cyclic_mode", "fixed_terminal"))
    if cyclic_mode not in {"fixed_terminal", "periodic_wrap"}:
        raise ValueError(
            f"cyclic_mode must be 'fixed_terminal' or 'periodic_wrap', got {cyclic_mode!r}"
        )
    standing_loss = _require_non_negative_float(
        payload.get("standing_loss", 0.0), "standing_loss"
    )
    if standing_loss >= 1.0:
        raise ValueError(f"standing_loss must be < 1, got {standing_loss}")
    marginal_cost_dispatch = _require_non_negative_float(
        payload.get("marginal_cost_dispatch", 0.0), "marginal_cost_dispatch"
    )
    marginal_cost_store = _require_non_negative_float(
        payload.get("marginal_cost_store", 0.0), "marginal_cost_store"
    )
    include_schedule = _require_bool(
        payload.get("include_schedule", False), "include_schedule"
    )

    H = int(scenario["horizon_steps"])
    dt = float(scenario["dt_hours"])
    demand: list[float] = scenario["demand_kw"]
    pv: list[float] = scenario["pv_kw"]
    c_imp: list[float] = scenario["import_prices_eur_per_kwh"]
    c_exp: list[float] = scenario["export_prices_eur_per_kwh"]
    g_imp_lim = float(scenario["grid_import_limit_kw"])
    g_exp_lim = float(scenario["grid_export_limit_kw"])
    bat: dict[str, float] = scenario["battery"]
    soc_min_kwh, soc_max_kwh, soc_init_kwh, has_storage = _battery_bounds_kwh(bat)

    # PyPSA block-ordered variables:
    # [0..H-1]      gen_import
    # [H..2H-1]     gen_export
    # [2H..3H-1]    su_p_store
    # [3H..4H-1]    su_p_dispatch
    # [4H..5H-1]    su_state_of_charge
    n_vars = 5 * H
    c = np.zeros(n_vars, dtype=float)
    bounds: list[tuple[float, float]] = []

    for t in range(H):
        c[t] = dt * c_imp[t]
        bounds.append((0.0, g_imp_lim))
    for t in range(H):
        c[H + t] = -dt * c_exp[t]
        bounds.append((0.0, g_exp_lim))
    for t in range(H):
        c[2 * H + t] = dt * marginal_cost_store
        bounds.append((0.0, bat["max_charge_kw"] if has_storage else 0.0))
    for t in range(H):
        c[3 * H + t] = dt * marginal_cost_dispatch
        bounds.append((0.0, bat["max_discharge_kw"] if has_storage else 0.0))
    for _t in range(H):
        bounds.append((soc_min_kwh, soc_max_kwh))

    decay = (1.0 - standing_loss) ** dt
    eta_store = bat["charge_efficiency"]
    eta_dispatch = bat["discharge_efficiency"]

    add_fixed_terminal = cyclic_soc and cyclic_mode == "fixed_terminal" and has_storage
    n_eq = 2 * H + (1 if add_fixed_terminal else 0)
    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_vals: list[float] = []
    b_eq = np.zeros(n_eq, dtype=float)

    for t in range(H):
        # Nodal bus balance (Kirchhoff KCL)
        eq_rows.extend((t, t, t, t))
        eq_cols.extend((t, H + t, 3 * H + t, 2 * H + t))
        eq_vals.extend((1.0, -1.0, 1.0, -1.0))
        b_eq[t] = demand[t] - pv[t]

        # StorageUnit state_of_charge transition
        row_soc = H + t
        if has_storage:
            eq_rows.extend((row_soc, row_soc, row_soc))
            eq_cols.extend((4 * H + t, 2 * H + t, 3 * H + t))
            eq_vals.extend((1.0, -eta_store * dt, dt / eta_dispatch))
            if t == 0:
                if cyclic_soc and cyclic_mode == "periodic_wrap":
                    if H == 1:
                        # Single-step wrap: (1 - decay)*E[0] - eta*p_s + p_d/eta = 0
                        eq_vals[-3] = 1.0 - decay
                    else:
                        eq_rows.append(row_soc)
                        eq_cols.append(4 * H + (H - 1))
                        eq_vals.append(-decay)
                    b_eq[row_soc] = 0.0
                else:
                    b_eq[row_soc] = decay * soc_init_kwh
            else:
                eq_rows.append(row_soc)
                eq_cols.append(4 * H + (t - 1))
                eq_vals.append(-decay)
                b_eq[row_soc] = 0.0
        else:
            eq_rows.append(row_soc)
            eq_cols.append(4 * H + t)
            eq_vals.append(1.0)
            b_eq[row_soc] = 0.0

    if add_fixed_terminal:
        row_term = 2 * H
        eq_rows.append(row_term)
        eq_cols.append(4 * H + (H - 1))
        eq_vals.append(1.0)
        b_eq[row_term] = soc_init_kwh

    status, x, obj_val, msg = _solve_sparse_lp(
        c, (eq_rows, eq_cols, eq_vals, n_eq), b_eq, bounds
    )
    schedule: dict[str, list[float]] | None = None
    if x is not None:
        schedule = {
            "grid_import_kw": [max(0.0, float(x[t])) for t in range(H)],
            "grid_export_kw": [max(0.0, float(x[H + t])) for t in range(H)],
            "battery_charge_kw": [max(0.0, float(x[2 * H + t])) for t in range(H)],
            "battery_discharge_kw": [max(0.0, float(x[3 * H + t])) for t in range(H)],
            "soc_kwh": [float(x[4 * H + t]) for t in range(H)],
        }

    return _format_lp_result(
        tool="pypsa_ref",
        mode=str(payload.get("mode", "custom")),
        status=status,
        solver_message=msg,
        objective_value=obj_val,
        scenario=scenario,
        schedule=schedule,
        conventions={
            "cyclic_soc": cyclic_soc,
            "cyclic_mode": cyclic_mode,
            "standing_loss_per_hour": standing_loss,
            "marginal_cost_dispatch": marginal_cost_dispatch,
            "marginal_cost_store": marginal_cost_store,
            "degradation_cost_eur_per_kwh": (
                marginal_cost_dispatch + marginal_cost_store
            ),
            "demand_charge_eur_per_kw": 0.0,
            "allow_pv_curtailment": False,
        },
        model_stats={
            "formulation": "PyPSA StorageUnit + Bus KCL (5*H block vars)",
            "n_variables": n_vars,
            "n_eq_constraints": n_eq,
            "n_ub_constraints": 0,
        },
        include_schedule=include_schedule,
        charge_variable_cost_eur_per_kwh=marginal_cost_store,
        discharge_variable_cost_eur_per_kwh=marginal_cost_dispatch,
    )


# ---------------------------------------------------------------------------
# 3. oemof.solph GenericStorage reference LP formulation (Krien et al. 2020)
# ---------------------------------------------------------------------------


def solve_oemof_solph_reference_lp(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve an independent ``oemof.solph`` ``Bus`` + ``GenericStorage`` LP.

    Follows ``oemof.solph`` (Krien et al. 2020):
    - Explicit ``Bus("electricity")`` balance:
      ``f_grid_to_bus[t] + f_stor_to_bus[t] - f_bus_to_grid[t] - f_bus_to_stor[t]
      = demand[t] - pv[t]``
    - Explicit ``H + 1`` storage content variables ``C[0], C[1], ..., C[H]``:
      - ``C[0] == initial_storage_level * nominal_storage_capacity``
      - ``C[t+1] = (1 - loss_rate)^dt * C[t] - fixed_loss * dt
                   + inflow_conversion_factor * dt * f_bus_to_stor[t]
                   - (dt / outflow_conversion_factor) * f_stor_to_bus[t]``
      - When ``balanced=True``: ``C[H] - C[0] == 0``.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dictionary")
    scenario = validate_benchmark_scenario(payload["scenario"])

    balanced = _require_bool(payload.get("balanced", False), "balanced")
    loss_rate = _require_non_negative_float(payload.get("loss_rate", 0.0), "loss_rate")
    if loss_rate >= 1.0:
        raise ValueError(f"loss_rate must be < 1, got {loss_rate}")
    fixed_losses_relative = _require_non_negative_float(
        payload.get("fixed_losses_relative", 0.0), "fixed_losses_relative"
    )
    fixed_losses_absolute = _require_non_negative_float(
        payload.get("fixed_losses_absolute", 0.0), "fixed_losses_absolute"
    )
    inflow_variable_cost = _require_non_negative_float(
        payload.get("inflow_variable_cost", 0.0), "inflow_variable_cost"
    )
    outflow_variable_cost = _require_non_negative_float(
        payload.get("outflow_variable_cost", 0.0), "outflow_variable_cost"
    )
    include_schedule = _require_bool(
        payload.get("include_schedule", False), "include_schedule"
    )

    H = int(scenario["horizon_steps"])
    dt = float(scenario["dt_hours"])
    demand: list[float] = scenario["demand_kw"]
    pv: list[float] = scenario["pv_kw"]
    c_imp: list[float] = scenario["import_prices_eur_per_kwh"]
    c_exp: list[float] = scenario["export_prices_eur_per_kwh"]
    g_imp_lim = float(scenario["grid_import_limit_kw"])
    g_exp_lim = float(scenario["grid_export_limit_kw"])
    bat: dict[str, float] = scenario["battery"]
    soc_min_kwh, soc_max_kwh, soc_init_kwh, has_storage = _battery_bounds_kwh(bat)

    # oemof.solph variable layout (5*H + 1 variables):
    # [0..H-1]      f_grid_to_bus   (Source -> Bus)
    # [H..2H-1]     f_bus_to_grid   (Bus -> Sink)
    # [2H..3H-1]    f_bus_to_stor   (Bus -> GenericStorage inflow)
    # [3H..4H-1]    f_stor_to_bus   (GenericStorage outflow -> Bus)
    # [4H..5H]      storage_content C[0..H]  (H + 1 variables!)
    n_vars = 5 * H + 1
    c = np.zeros(n_vars, dtype=float)
    bounds: list[tuple[float, float]] = []

    for t in range(H):
        c[t] = dt * c_imp[t]
        bounds.append((0.0, g_imp_lim))
    for t in range(H):
        c[H + t] = -dt * c_exp[t]
        bounds.append((0.0, g_exp_lim))
    for t in range(H):
        c[2 * H + t] = dt * inflow_variable_cost
        bounds.append((0.0, bat["max_charge_kw"] if has_storage else 0.0))
    for t in range(H):
        c[3 * H + t] = dt * outflow_variable_cost
        bounds.append((0.0, bat["max_discharge_kw"] if has_storage else 0.0))
    # C[0..H] bounds
    for _k in range(H + 1):
        bounds.append((soc_min_kwh, soc_max_kwh))

    decay = (1.0 - loss_rate) ** dt
    eta_in = bat["charge_efficiency"]
    eta_out = bat["discharge_efficiency"]
    fixed_loss_kw = (
        fixed_losses_relative * bat["capacity_kwh"] + fixed_losses_absolute
        if has_storage
        else 0.0
    )

    # Constraints:
    # - H Bus balance rows
    # - 1 initial content constraint: C[0] = soc_init_kwh
    # - H GenericStorage content transition rows: C[t+1] - decay*C[t] - ... = -fixed_loss*dt
    # - Optional 1 balanced constraint: C[H] - C[0] = 0
    add_balanced = balanced and has_storage
    n_eq = 2 * H + 1 + (1 if add_balanced else 0)
    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_vals: list[float] = []
    b_eq = np.zeros(n_eq, dtype=float)

    for t in range(H):
        # Bus("electricity") balance
        eq_rows.extend((t, t, t, t))
        eq_cols.extend((t, 3 * H + t, H + t, 2 * H + t))
        eq_vals.extend((1.0, 1.0, -1.0, -1.0))
        b_eq[t] = demand[t] - pv[t]

    # Row H: C[0] = soc_init_kwh
    eq_rows.append(H)
    eq_cols.append(4 * H)
    eq_vals.append(1.0)
    b_eq[H] = soc_init_kwh if has_storage else 0.0

    # Rows H+1 .. 2H: C[t+1] - decay*C[t] - eta_in*dt*inflow + (dt/eta_out)*outflow = -fixed_loss*dt
    for t in range(H):
        row_c = H + 1 + t
        c_curr = 4 * H + t
        c_next = 4 * H + t + 1
        if has_storage:
            eq_rows.extend((row_c, row_c, row_c, row_c))
            eq_cols.extend((c_next, c_curr, 2 * H + t, 3 * H + t))
            eq_vals.extend((1.0, -decay, -eta_in * dt, dt / eta_out))
            b_eq[row_c] = -fixed_loss_kw * dt
        else:
            eq_rows.append(row_c)
            eq_cols.append(c_next)
            eq_vals.append(1.0)
            b_eq[row_c] = 0.0

    if add_balanced:
        row_bal = 2 * H + 1
        eq_rows.extend((row_bal, row_bal))
        eq_cols.extend((4 * H + H, 4 * H))
        eq_vals.extend((1.0, -1.0))
        b_eq[row_bal] = 0.0

    status, x, obj_val, msg = _solve_sparse_lp(
        c, (eq_rows, eq_cols, eq_vals, n_eq), b_eq, bounds
    )
    schedule: dict[str, list[float]] | None = None
    if x is not None:
        schedule = {
            "grid_import_kw": [max(0.0, float(x[t])) for t in range(H)],
            "grid_export_kw": [max(0.0, float(x[H + t])) for t in range(H)],
            "battery_charge_kw": [max(0.0, float(x[2 * H + t])) for t in range(H)],
            "battery_discharge_kw": [max(0.0, float(x[3 * H + t])) for t in range(H)],
            # End-of-step storage contents C[1..H]
            "soc_kwh": [float(x[4 * H + 1 + t]) for t in range(H)],
        }

    return _format_lp_result(
        tool="oemof_solph_ref",
        mode=str(payload.get("mode", "custom")),
        status=status,
        solver_message=msg,
        objective_value=obj_val,
        scenario=scenario,
        schedule=schedule,
        conventions={
            "cyclic_soc": balanced,
            "cyclic_mode": "fixed_terminal",
            "standing_loss_per_hour": loss_rate,
            "fixed_loss_kw": fixed_loss_kw,
            "inflow_variable_cost": inflow_variable_cost,
            "outflow_variable_cost": outflow_variable_cost,
            "degradation_cost_eur_per_kwh": (
                inflow_variable_cost + outflow_variable_cost
            ),
            "demand_charge_eur_per_kw": 0.0,
            "allow_pv_curtailment": False,
        },
        model_stats={
            "formulation": "oemof.solph Bus + GenericStorage (5*H + 1 vars, C[0..H])",
            "n_variables": n_vars,
            "n_eq_constraints": n_eq,
            "n_ub_constraints": 0,
        },
        include_schedule=include_schedule,
        charge_variable_cost_eur_per_kwh=inflow_variable_cost,
        discharge_variable_cost_eur_per_kwh=outflow_variable_cost,
    )


# ---------------------------------------------------------------------------
# 4. EMHASS / REopt behind-the-meter economic dispatch LP formulation
# ---------------------------------------------------------------------------


def solve_emhass_reopt_reference_lp(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve an independent EMHASS / REopt behind-the-meter dispatch LP.

    Models BTM tariff & asset features from EMHASS and NREL ``REopt.jl``:
    - Peak demand charge epigraph variable ``P_peak``:
      ``p_grid_import[t] - P_peak <= 0`` for all ``t``, objective ``+ c_peak * P_peak``
    - Battery full-equivalent-cycle degradation cost:
      ``+ sum_t c_deg * dt * 0.5 * (p_ch[t] + p_dis[t])``
    - Optional PV curtailment variable ``0 <= p_pv_curtail[t] <= pv[t]``
      (avoids paying negative feed-in tariffs during negative EPEX hours)
    - Configurable ``terminal_soc_mode``:
      - ``"free"``: unconstrained terminal SoC in ``[soc_min, soc_max]``
      - ``"equal_initial"``: ``E[H-1] == E_init`` (EMHASS default ``socfinal == socinit``)
      - ``"min_initial"``: ``E[H-1] >= E_init`` (REopt non-depleting floor)
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dictionary")
    scenario = validate_benchmark_scenario(payload["scenario"])

    demand_charge = _require_non_negative_float(
        payload.get("demand_charge_eur_per_kw", 0.0), "demand_charge_eur_per_kw"
    )
    degradation_cost = _require_non_negative_float(
        payload.get("degradation_cost_eur_per_kwh", 0.0),
        "degradation_cost_eur_per_kwh",
    )
    standing_loss = _require_non_negative_float(
        payload.get("standing_loss_per_hour", 0.0), "standing_loss_per_hour"
    )
    if standing_loss >= 1.0:
        raise ValueError(f"standing_loss_per_hour must be < 1, got {standing_loss}")
    allow_pv_curtailment = _require_bool(
        payload.get("allow_pv_curtailment", False), "allow_pv_curtailment"
    )
    terminal_soc_mode = str(payload.get("terminal_soc_mode", "free"))
    if terminal_soc_mode not in {"free", "equal_initial", "min_initial"}:
        raise ValueError(
            "terminal_soc_mode must be 'free', 'equal_initial', or 'min_initial', "
            f"got {terminal_soc_mode!r}"
        )
    include_schedule = _require_bool(
        payload.get("include_schedule", False), "include_schedule"
    )

    H = int(scenario["horizon_steps"])
    dt = float(scenario["dt_hours"])
    demand: list[float] = scenario["demand_kw"]
    pv: list[float] = scenario["pv_kw"]
    c_imp: list[float] = scenario["import_prices_eur_per_kwh"]
    c_exp: list[float] = scenario["export_prices_eur_per_kwh"]
    g_imp_lim = float(scenario["grid_import_limit_kw"])
    g_exp_lim = float(scenario["grid_export_limit_kw"])
    bat: dict[str, float] = scenario["battery"]
    soc_min_kwh, soc_max_kwh, soc_init_kwh, has_storage = _battery_bounds_kwh(bat)

    # Variable layout (6*H + 1 variables):
    # per step t: [gi, ge, bc, bd, soc, pv_curt] at 6*t + 0..5
    # global scalar: p_peak at 6*H
    n_vars = 6 * H + 1
    peak_idx = 6 * H
    c = np.zeros(n_vars, dtype=float)
    bounds: list[tuple[float, float]] = []

    for t in range(H):
        base = 6 * t
        c[base] = dt * c_imp[t]
        c[base + 1] = -dt * c_exp[t]
        c[base + 2] = 0.5 * dt * degradation_cost
        c[base + 3] = 0.5 * dt * degradation_cost
        bounds.append((0.0, g_imp_lim))
        bounds.append((0.0, g_exp_lim))
        bounds.append((0.0, bat["max_charge_kw"] if has_storage else 0.0))
        bounds.append((0.0, bat["max_discharge_kw"] if has_storage else 0.0))
        bounds.append((soc_min_kwh, soc_max_kwh))
        bounds.append((0.0, pv[t] if allow_pv_curtailment else 0.0))
    c[peak_idx] = demand_charge
    bounds.append((0.0, g_imp_lim))

    decay = (1.0 - standing_loss) ** dt
    eta_c = bat["charge_efficiency"]
    eta_d = bat["discharge_efficiency"]

    add_eq_term = has_storage and terminal_soc_mode == "equal_initial"
    n_eq = 2 * H + (1 if add_eq_term else 0)
    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_vals: list[float] = []
    b_eq = np.zeros(n_eq, dtype=float)

    for t in range(H):
        base = 6 * t
        gi_i, ge_i, bc_i, bd_i, soc_i, curt_i = (
            base,
            base + 1,
            base + 2,
            base + 3,
            base + 4,
            base + 5,
        )
        # BTM balance: gi - ge + bd - bc - pv_curt = demand - pv
        eq_rows.extend((t, t, t, t, t))
        eq_cols.extend((gi_i, ge_i, bd_i, bc_i, curt_i))
        eq_vals.extend((1.0, -1.0, 1.0, -1.0, -1.0))
        b_eq[t] = demand[t] - pv[t]

        row_soc = H + t
        if has_storage:
            eq_rows.extend((row_soc, row_soc, row_soc))
            eq_cols.extend((soc_i, bc_i, bd_i))
            eq_vals.extend((1.0, -eta_c * dt, dt / eta_d))
            if t == 0:
                b_eq[row_soc] = decay * soc_init_kwh
            else:
                eq_rows.append(row_soc)
                eq_cols.append(6 * (t - 1) + 4)
                eq_vals.append(-decay)
                b_eq[row_soc] = 0.0
        else:
            eq_rows.append(row_soc)
            eq_cols.append(soc_i)
            eq_vals.append(1.0)
            b_eq[row_soc] = 0.0

    if add_eq_term:
        row_term = 2 * H
        eq_rows.append(row_term)
        eq_cols.append(6 * (H - 1) + 4)
        eq_vals.append(1.0)
        b_eq[row_term] = soc_init_kwh

    # Inequalities:
    # - H peak epigraph constraints: gi[t] - p_peak <= 0
    # - Optional terminal floor: -soc[H-1] <= -soc_init_kwh
    add_ub_term = has_storage and terminal_soc_mode == "min_initial"
    n_ub = H + (1 if add_ub_term else 0)
    ub_rows: list[int] = []
    ub_cols: list[int] = []
    ub_vals: list[float] = []
    b_ub = np.zeros(n_ub, dtype=float)
    for t in range(H):
        ub_rows.extend((t, t))
        ub_cols.extend((6 * t, peak_idx))
        ub_vals.extend((1.0, -1.0))
        b_ub[t] = 0.0
    if add_ub_term:
        ub_rows.append(H)
        ub_cols.append(6 * (H - 1) + 4)
        ub_vals.append(-1.0)
        b_ub[H] = -soc_init_kwh

    status, x, obj_val, msg = _solve_sparse_lp(
        c,
        (eq_rows, eq_cols, eq_vals, n_eq),
        b_eq,
        bounds,
        a_ub_triplets=(ub_rows, ub_cols, ub_vals, n_ub),
        b_ub=b_ub,
    )
    schedule: dict[str, list[float]] | None = None
    if x is not None:
        schedule = {
            "grid_import_kw": [max(0.0, float(x[6 * t])) for t in range(H)],
            "grid_export_kw": [max(0.0, float(x[6 * t + 1])) for t in range(H)],
            "battery_charge_kw": [max(0.0, float(x[6 * t + 2])) for t in range(H)],
            "battery_discharge_kw": [max(0.0, float(x[6 * t + 3])) for t in range(H)],
            "soc_kwh": [float(x[6 * t + 4]) for t in range(H)],
            "pv_curtail_kw": [max(0.0, float(x[6 * t + 5])) for t in range(H)],
        }

    return _format_lp_result(
        tool="emhass_reopt_ref",
        mode=str(payload.get("mode", "custom")),
        status=status,
        solver_message=msg,
        objective_value=obj_val,
        scenario=scenario,
        schedule=schedule,
        conventions={
            "cyclic_soc": terminal_soc_mode == "equal_initial",
            "cyclic_mode": "fixed_terminal",
            "terminal_soc_mode": terminal_soc_mode,
            "standing_loss_per_hour": standing_loss,
            "degradation_cost_eur_per_kwh": degradation_cost,
            "demand_charge_eur_per_kw": demand_charge,
            "allow_pv_curtailment": allow_pv_curtailment,
        },
        model_stats={
            "formulation": "EMHASS/REopt BTM LP (6*H + 1 vars, peak epigraph)",
            "n_variables": n_vars,
            "n_eq_constraints": n_eq,
            "n_ub_constraints": n_ub,
        },
        include_schedule=include_schedule,
    )


# ---------------------------------------------------------------------------
# Convention delta decomposition & multi-tool comparison
# ---------------------------------------------------------------------------


def _extract_total_cost(result: dict[str, Any]) -> float:
    kpis = result.get("kpis")
    if not isinstance(kpis, dict):
        raise ValueError(
            f"Tool {result.get('tool')} failed with status {result.get('status')}"
        )
    return float(kpis["total_cost_eur"])


def _extract_total_cost_optional(result: dict[str, Any]) -> float | None:
    if not result.get("feasible"):
        return None
    kpis = result.get("kpis")
    if not isinstance(kpis, dict):
        return None
    return float(kpis["total_cost_eur"])


def _extract_energy_cost_optional(result: dict[str, Any]) -> float | None:
    if not result.get("feasible"):
        return None
    kpis = result.get("kpis")
    if not isinstance(kpis, dict):
        return None
    return float(kpis["energy_cost_eur"])


def _delta_or_none(target: float | None, reference: float | None) -> float | None:
    if target is None or reference is None:
        return None
    return target - reference


def _build_waterfall(
    *,
    base_cost: float,
    target_res: dict[str, Any],
    target_cost: float | None,
    step_specs: list[tuple[str, dict[str, Any], float | None, float | None]],
) -> dict[str, Any]:
    """Assemble an additive waterfall, propagating None cleanly if any step is infeasible."""
    steps: list[dict[str, Any]] = []
    all_steps_feasible = True
    for factor, step_res, step_cost, prev_cost in step_specs:
        step_feasible = bool(step_res.get("feasible")) and step_cost is not None
        delta = _delta_or_none(step_cost, prev_cost) if step_feasible else None
        if not step_feasible or delta is None:
            all_steps_feasible = False
        steps.append(
            {
                "factor": factor,
                "feasible": step_feasible,
                "status": str(step_res.get("status", "error")),
                "delta_eur": delta,
            }
        )

    target_feasible = bool(target_res.get("feasible")) and target_cost is not None
    total_delta = _delta_or_none(target_cost, base_cost) if target_feasible else None
    wf_feasible = target_feasible and all_steps_feasible
    if wf_feasible and total_delta is not None:
        wf_sum = math.fsum(float(s["delta_eur"]) for s in steps)
        residual: float | None = abs(total_delta - wf_sum)
    else:
        residual = None

    if not target_feasible:
        wf_status = str(target_res.get("status", "infeasible"))
    elif wf_feasible:
        wf_status = "optimal"
    else:
        wf_status = next(
            (str(s["status"]) for s in steps if not s["feasible"]),
            "infeasible",
        )

    return {
        "feasible": wf_feasible,
        "status": wf_status,
        "baseline_eur": base_cost,
        "target_eur": target_cost,
        "delta_eur": total_delta,
        "total_delta_eur": total_delta,
        "steps": steps,
        "unexplained_residual_eur": residual,
    }


def decompose_convention_deltas(payload: dict[str, Any]) -> dict[str, Any]:
    """Quantify exact EUR deltas caused by each EMS tool convention difference.

    Computes both one-at-a-time (OAT) deltas from the harmonized ``ezcross-ems``
    baseline and exact step-by-step cumulative waterfalls whose increments sum
    to ``native_tool_cost - harmonized_base_cost`` with ``< 1e-9 EUR`` residual.
    Tightened variants that become infeasible are reported cleanly with
    ``feasible=False``, ``status``, and ``delta_eur=None``.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dictionary")
    scenario = validate_benchmark_scenario(payload["scenario"])
    native = scenario["native_conventions"]
    standing_loss = float(native["standing_loss_per_hour"])
    degradation_cost = float(native["degradation_cost_eur_per_kwh"])
    demand_charge = float(native["demand_charge_eur_per_kw"])
    allow_curtail = bool(native["allow_pv_curtailment_native"])

    # Baseline: harmonized ezcross-ems cost-min LP
    base_res = solve_ezcross_reference_lp(
        {"scenario": scenario, "objective_mode": "cost_min", "cyclic_soc": False}
    )
    if not base_res["feasible"]:
        return {
            "status": base_res["status"],
            "baseline_cost_eur": None,
            "one_at_a_time_deltas": {},
            "waterfalls": {},
        }

    base_cost = _extract_total_cost(base_res)
    base_peak = float(base_res["kpis"]["peak_import_kw"])
    base_term_soc = float(base_res["kpis"]["terminal_soc_kwh"])
    init_soc = float(base_res["kpis"]["initial_soc_kwh"])

    # --- One-at-a-time (OAT) deltas from harmonized baseline ---
    # (a) Cyclic terminal SoC constraint (E[H-1] == E_init)
    oat_cyclic = solve_pypsa_reference_lp(
        {
            "scenario": scenario,
            "cyclic_state_of_charge": True,
            "cyclic_mode": "fixed_terminal",
            "standing_loss": 0.0,
        }
    )
    oat_cyclic_cost = _extract_total_cost_optional(oat_cyclic)

    # (a2) PyPSA periodic wrap (E[-1] == E[H-1], optimal periodic start)
    oat_periodic = solve_pypsa_reference_lp(
        {
            "scenario": scenario,
            "cyclic_state_of_charge": True,
            "cyclic_mode": "periodic_wrap",
            "standing_loss": 0.0,
        }
    )
    oat_periodic_cost = _extract_total_cost_optional(oat_periodic)

    # (b) Standing self-discharge loss
    oat_loss = solve_pypsa_reference_lp(
        {
            "scenario": scenario,
            "cyclic_state_of_charge": False,
            "standing_loss": standing_loss,
        }
    )
    oat_loss_cost = _extract_total_cost_optional(oat_loss)

    # (c) Battery throughput degradation cost
    oat_deg = solve_emhass_reopt_reference_lp(
        {
            "scenario": scenario,
            "degradation_cost_eur_per_kwh": degradation_cost,
            "demand_charge_eur_per_kw": 0.0,
            "terminal_soc_mode": "free",
            "allow_pv_curtailment": False,
        }
    )
    oat_deg_total = _extract_total_cost_optional(oat_deg)
    oat_deg_energy = _extract_energy_cost_optional(oat_deg)

    # (d) Peak demand charge
    oat_dc = solve_emhass_reopt_reference_lp(
        {
            "scenario": scenario,
            "degradation_cost_eur_per_kwh": 0.0,
            "demand_charge_eur_per_kw": demand_charge,
            "terminal_soc_mode": "free",
            "allow_pv_curtailment": False,
        }
    )
    oat_dc_total = _extract_total_cost_optional(oat_dc)
    oat_dc_energy = _extract_energy_cost_optional(oat_dc)
    oat_dc_peak: float | None = (
        float(oat_dc["kpis"]["peak_import_kw"])
        if oat_dc["feasible"] and isinstance(oat_dc.get("kpis"), dict)
        else None
    )

    # (e) Objective choice: export-minimizing vs cost-minimizing
    oat_export_free = solve_ezcross_reference_lp(
        {"scenario": scenario, "objective_mode": "export_min", "cyclic_soc": False}
    )
    oat_export_free_bill = _extract_energy_cost_optional(oat_export_free)

    oat_export_cyclic = solve_ezcross_reference_lp(
        {"scenario": scenario, "objective_mode": "export_min", "cyclic_soc": True}
    )
    oat_export_cyclic_bill = _extract_energy_cost_optional(oat_export_cyclic)

    # (f) PV curtailment option (material under negative export prices)
    oat_curtail = solve_emhass_reopt_reference_lp(
        {
            "scenario": scenario,
            "degradation_cost_eur_per_kwh": 0.0,
            "demand_charge_eur_per_kw": 0.0,
            "terminal_soc_mode": "free",
            "allow_pv_curtailment": True,
        }
    )
    oat_curtail_cost = _extract_total_cost_optional(oat_curtail)

    # --- Cumulative additive waterfalls to native defaults ---
    # Waterfall 1: Harmonized -> PyPSA native (cyclic + standing_loss)
    pypsa_native = solve_pypsa_reference_lp(
        {
            "scenario": scenario,
            "cyclic_state_of_charge": True,
            "cyclic_mode": "fixed_terminal",
            "standing_loss": standing_loss,
        }
    )
    pypsa_native_cost = _extract_total_cost_optional(pypsa_native)
    wf_pypsa = _build_waterfall(
        base_cost=base_cost,
        target_res=pypsa_native,
        target_cost=pypsa_native_cost,
        step_specs=[
            ("cyclic_terminal_soc", oat_cyclic, oat_cyclic_cost, base_cost),
            (
                "standing_loss_given_cyclic",
                pypsa_native,
                pypsa_native_cost,
                oat_cyclic_cost,
            ),
        ],
    )

    # Waterfall 2: Harmonized -> oemof.solph native (balanced + loss_rate)
    oemof_native = solve_oemof_solph_reference_lp(
        {
            "scenario": scenario,
            "balanced": True,
            "loss_rate": standing_loss,
        }
    )
    oemof_native_cost = _extract_total_cost_optional(oemof_native)
    wf_oemof = _build_waterfall(
        base_cost=base_cost,
        target_res=oemof_native,
        target_cost=oemof_native_cost,
        step_specs=[
            ("balanced_terminal_soc", oat_cyclic, oat_cyclic_cost, base_cost),
            (
                "loss_rate_given_balanced",
                oemof_native,
                oemof_native_cost,
                oat_cyclic_cost,
            ),
        ],
    )

    # Waterfall 3: Harmonized -> EMHASS/REopt native
    # Base -> +cyclic -> +degradation -> +demand_charge -> [+pv_curtailment]
    step_cyc_deg = solve_emhass_reopt_reference_lp(
        {
            "scenario": scenario,
            "terminal_soc_mode": "equal_initial",
            "degradation_cost_eur_per_kwh": degradation_cost,
            "demand_charge_eur_per_kw": 0.0,
            "allow_pv_curtailment": False,
        }
    )
    cost_cyc_deg = _extract_total_cost_optional(step_cyc_deg)

    step_cyc_deg_dc = solve_emhass_reopt_reference_lp(
        {
            "scenario": scenario,
            "terminal_soc_mode": "equal_initial",
            "degradation_cost_eur_per_kwh": degradation_cost,
            "demand_charge_eur_per_kw": demand_charge,
            "allow_pv_curtailment": False,
        }
    )
    cost_cyc_deg_dc = _extract_total_cost_optional(step_cyc_deg_dc)

    if allow_curtail:
        emhass_native = solve_emhass_reopt_reference_lp(
            {
                "scenario": scenario,
                "terminal_soc_mode": "equal_initial",
                "degradation_cost_eur_per_kwh": degradation_cost,
                "demand_charge_eur_per_kw": demand_charge,
                "allow_pv_curtailment": True,
            }
        )
        emhass_native_cost = _extract_total_cost_optional(emhass_native)
    else:
        emhass_native = step_cyc_deg_dc
        emhass_native_cost = cost_cyc_deg_dc

    emhass_step_specs: list[tuple[str, dict[str, Any], float | None, float | None]] = [
        ("cyclic_terminal_soc", oat_cyclic, oat_cyclic_cost, base_cost),
        ("battery_degradation_cost", step_cyc_deg, cost_cyc_deg, oat_cyclic_cost),
        ("peak_demand_charge", step_cyc_deg_dc, cost_cyc_deg_dc, cost_cyc_deg),
    ]
    if allow_curtail:
        emhass_step_specs.append(
            (
                "pv_curtailment_option",
                emhass_native,
                emhass_native_cost,
                cost_cyc_deg_dc,
            )
        )
    wf_emhass = _build_waterfall(
        base_cost=base_cost,
        target_res=emhass_native,
        target_cost=emhass_native_cost,
        step_specs=emhass_step_specs,
    )

    # Waterfall 4: Harmonized -> ezcross-engine MILPDispatch (cyclic + export_min)
    wf_engine = _build_waterfall(
        base_cost=base_cost,
        target_res=oat_export_cyclic,
        target_cost=oat_export_cyclic_bill,
        step_specs=[
            ("cyclic_terminal_soc", oat_cyclic, oat_cyclic_cost, base_cost),
            (
                "export_min_vs_cost_min_objective",
                oat_export_cyclic,
                oat_export_cyclic_bill,
                oat_cyclic_cost,
            ),
        ],
    )

    one_at_a_time_deltas: dict[str, dict[str, Any]] = {
        "cyclic_soc": {
            "feasible": bool(oat_cyclic["feasible"]),
            "status": oat_cyclic["status"],
            "delta_eur": _delta_or_none(oat_cyclic_cost, base_cost),
            "cost_eur": oat_cyclic_cost,
            "base_terminal_soc_depletion_kwh": init_soc - base_term_soc,
        },
        "pypsa_periodic_wrap": {
            "feasible": bool(oat_periodic["feasible"]),
            "status": oat_periodic["status"],
            "delta_eur": _delta_or_none(oat_periodic_cost, base_cost),
            "cost_eur": oat_periodic_cost,
            "optimal_periodic_soc_kwh": (
                float(oat_periodic["kpis"]["terminal_soc_kwh"])
                if oat_periodic["feasible"]
                and isinstance(oat_periodic.get("kpis"), dict)
                else None
            ),
        },
        "standing_loss": {
            "feasible": bool(oat_loss["feasible"]),
            "status": oat_loss["status"],
            "standing_loss_per_hour": standing_loss,
            "delta_eur": _delta_or_none(oat_loss_cost, base_cost),
            "cost_eur": oat_loss_cost,
        },
        "degradation_cost": {
            "feasible": bool(oat_deg["feasible"]),
            "status": oat_deg["status"],
            "degradation_cost_eur_per_kwh": degradation_cost,
            "delta_eur": _delta_or_none(oat_deg_total, base_cost),
            "total_cost_delta_eur": _delta_or_none(oat_deg_total, base_cost),
            "energy_bill_delta_eur": _delta_or_none(oat_deg_energy, base_cost),
            "degradation_charge_eur": (
                float(oat_deg["kpis"]["degradation_cost_eur"])
                if oat_deg["feasible"] and isinstance(oat_deg.get("kpis"), dict)
                else None
            ),
            "cycles_base": float(base_res["kpis"]["battery_cycles"]),
            "cycles_with_degradation": (
                float(oat_deg["kpis"]["battery_cycles"])
                if oat_deg["feasible"] and isinstance(oat_deg.get("kpis"), dict)
                else None
            ),
            "simultaneous_battery_kw_base": float(
                base_res["residuals"]["max_simultaneous_battery_kw"]
            ),
            "simultaneous_battery_kw_with_degradation": (
                float(oat_deg["residuals"]["max_simultaneous_battery_kw"])
                if oat_deg["feasible"] and isinstance(oat_deg.get("residuals"), dict)
                else None
            ),
        },
        "demand_charge": {
            "feasible": bool(oat_dc["feasible"]),
            "status": oat_dc["status"],
            "demand_charge_eur_per_kw": demand_charge,
            "delta_eur": _delta_or_none(oat_dc_total, base_cost),
            "total_cost_delta_eur": _delta_or_none(oat_dc_total, base_cost),
            "energy_bill_delta_eur": _delta_or_none(oat_dc_energy, base_cost),
            "demand_charge_cost_eur": (
                float(oat_dc["kpis"]["demand_charge_cost_eur"])
                if oat_dc["feasible"] and isinstance(oat_dc.get("kpis"), dict)
                else None
            ),
            "peak_import_kw_base": base_peak,
            "peak_import_kw_with_charge": oat_dc_peak,
            "peak_shaving_kw": (
                base_peak - oat_dc_peak if oat_dc_peak is not None else None
            ),
        },
        "objective_export_min": {
            "feasible": bool(oat_export_free["feasible"])
            and bool(oat_export_cyclic["feasible"]),
            "status": (
                oat_export_cyclic["status"]
                if not oat_export_cyclic["feasible"]
                else oat_export_free["status"]
            ),
            "free_feasible": bool(oat_export_free["feasible"]),
            "free_status": oat_export_free["status"],
            "cyclic_feasible": bool(oat_export_cyclic["feasible"]),
            "cyclic_status": oat_export_cyclic["status"],
            "delta_eur": _delta_or_none(oat_export_cyclic_bill, base_cost),
            "free_terminal_bill_delta_eur": _delta_or_none(
                oat_export_free_bill, base_cost
            ),
            "cyclic_bill_delta_eur": _delta_or_none(oat_export_cyclic_bill, base_cost),
            "pure_objective_delta_given_cyclic_eur": _delta_or_none(
                oat_export_cyclic_bill, oat_cyclic_cost
            ),
            "export_min_cyclic_bill_eur": oat_export_cyclic_bill,
        },
        "pv_curtailment": {
            "feasible": bool(oat_curtail["feasible"]),
            "status": oat_curtail["status"],
            "delta_eur": _delta_or_none(oat_curtail_cost, base_cost),
            "cost_eur": oat_curtail_cost,
            "curtailed_kwh": (
                float(oat_curtail["kpis"]["total_pv_curtailed_kwh"])
                if oat_curtail["feasible"] and isinstance(oat_curtail.get("kpis"), dict)
                else None
            ),
        },
    }

    waterfalls: dict[str, dict[str, Any]] = {
        "pypsa_native": wf_pypsa,
        "oemof_solph_native": wf_oemof,
        "emhass_reopt_native": wf_emhass,
        "ezcross_engine_export_min": wf_engine,
    }
    all_variants_feasible = all(
        bool(entry["feasible"]) for entry in one_at_a_time_deltas.values()
    ) and all(bool(wf["feasible"]) for wf in waterfalls.values())

    return {
        "status": "optimal" if all_variants_feasible else "partial",
        "baseline_cost_eur": base_cost,
        "one_at_a_time_deltas": one_at_a_time_deltas,
        "waterfalls": waterfalls,
    }


def compare_ems_tool_results(payload: dict[str, Any]) -> dict[str, Any]:
    """Run full harmonized + native multi-tool EMS benchmark comparison.

    Accepts either ``payload["scenario"]`` (dict) or ``payload["scenario_name"]``
    (str), plus optional ``payload["external_schedules"]`` (mapping of algorithm
    label -> ``{"schedule": {...}, "harmonized_reference": bool, ...}``) to
    cross-check live ``ezcross-ems`` solvers (``solve_milp``, ``MILPDispatch``,
    ``solve_mpc``, ``solve_rule_based``) against the three open-source tool
    reference LP formulations. An external spec with ``"exclusive_flows": True``
    (a solver that forbids simultaneous charge/discharge and import/export, like
    ``solve_milp``) is checked against the ``ezcross-ems`` reference solved with
    the same complementarity binaries instead of the plain LP.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dictionary")

    if "scenario" in payload and payload["scenario"] is not None:
        scenario = validate_benchmark_scenario(payload["scenario"])
    elif "scenario_name" in payload:
        scenario = get_reference_scenario(str(payload["scenario_name"]))
    else:
        raise ValueError("payload must provide 'scenario' or 'scenario_name'")

    tol_eur = _require_positive_float(
        payload.get("harmonized_tolerance_eur", _LP_AGREEMENT_TOLERANCE_EUR),
        "harmonized_tolerance_eur",
    )
    include_schedules = _require_bool(
        payload.get("include_schedules", False), "include_schedules"
    )

    # 1. Harmonized reference LP formulations (identical conventions)
    harmonized_tools: dict[str, dict[str, Any]] = {
        "ezcross_ems_lp": solve_ezcross_reference_lp(
            {
                "scenario": scenario,
                "objective_mode": "cost_min",
                "cyclic_soc": False,
                "mode": "harmonized",
                "include_schedule": include_schedules,
            }
        ),
        "pypsa_ref": solve_pypsa_reference_lp(
            {
                "scenario": scenario,
                "cyclic_state_of_charge": False,
                "standing_loss": 0.0,
                "mode": "harmonized",
                "include_schedule": include_schedules,
            }
        ),
        "oemof_solph_ref": solve_oemof_solph_reference_lp(
            {
                "scenario": scenario,
                "balanced": False,
                "loss_rate": 0.0,
                "mode": "harmonized",
                "include_schedule": include_schedules,
            }
        ),
        "emhass_reopt_ref": solve_emhass_reopt_reference_lp(
            {
                "scenario": scenario,
                "demand_charge_eur_per_kw": 0.0,
                "degradation_cost_eur_per_kwh": 0.0,
                "standing_loss_per_hour": 0.0,
                "allow_pv_curtailment": False,
                "terminal_soc_mode": "free",
                "mode": "harmonized",
                "include_schedule": include_schedules,
            }
        ),
    }

    # 2. Native default tool formulations
    native = scenario["native_conventions"]
    native_tools: dict[str, dict[str, Any]] = {
        "pypsa_native": solve_pypsa_reference_lp(
            {
                "scenario": scenario,
                "cyclic_state_of_charge": True,
                "cyclic_mode": "fixed_terminal",
                "standing_loss": float(native["standing_loss_per_hour"]),
                "mode": "native",
                "include_schedule": include_schedules,
            }
        ),
        "pypsa_periodic_wrap": solve_pypsa_reference_lp(
            {
                "scenario": scenario,
                "cyclic_state_of_charge": True,
                "cyclic_mode": "periodic_wrap",
                "standing_loss": float(native["standing_loss_per_hour"]),
                "mode": "native_periodic_wrap",
                "include_schedule": include_schedules,
            }
        ),
        "oemof_solph_native": solve_oemof_solph_reference_lp(
            {
                "scenario": scenario,
                "balanced": True,
                "loss_rate": float(native["standing_loss_per_hour"]),
                "mode": "native",
                "include_schedule": include_schedules,
            }
        ),
        "emhass_reopt_native": solve_emhass_reopt_reference_lp(
            {
                "scenario": scenario,
                "demand_charge_eur_per_kw": float(native["demand_charge_eur_per_kw"]),
                "degradation_cost_eur_per_kwh": float(
                    native["degradation_cost_eur_per_kwh"]
                ),
                "standing_loss_per_hour": 0.0,
                "allow_pv_curtailment": bool(native["allow_pv_curtailment_native"]),
                "terminal_soc_mode": "equal_initial",
                "mode": "native",
                "include_schedule": include_schedules,
            }
        ),
        "ezcross_engine_export_min_lp": solve_ezcross_reference_lp(
            {
                "scenario": scenario,
                "objective_mode": "export_min",
                "cyclic_soc": True,
                "mode": "native_export_min",
                "include_schedule": include_schedules,
            }
        ),
    }

    # 3. Verify harmonized LP agreement
    lp_feasible = all(bool(r["feasible"]) for r in harmonized_tools.values())
    lp_costs: dict[str, float] = {}
    if lp_feasible:
        for tool_name, res in harmonized_tools.items():
            lp_costs[tool_name] = _extract_total_cost(res)
        min_lp = min(lp_costs.values())
        max_lp = max(lp_costs.values())
        max_lp_spread = max_lp - min_lp
        ref_cost_eur: float | None = lp_costs["ezcross_ems_lp"]
    else:
        max_lp_spread = math.inf
        ref_cost_eur = None

    # Verify native PyPSA vs native oemof.solph exact agreement
    pypsa_oemof_native_diff: float | None = None
    if (
        native_tools["pypsa_native"]["feasible"]
        and native_tools["oemof_solph_native"]["feasible"]
    ):
        pypsa_oemof_native_diff = abs(
            _extract_total_cost(native_tools["pypsa_native"])
            - _extract_total_cost(native_tools["oemof_solph_native"])
        )

    # 4. Evaluate optional external / platform schedules
    raw_external = payload.get("external_schedules", {})
    if not isinstance(raw_external, dict):
        raise ValueError("external_schedules must be a dictionary")

    external_results: dict[str, dict[str, Any]] = {}
    external_harmonized_diffs: list[float] = []
    all_ext_harmonized_ok = True
    exclusive_ref_cost_eur: float | None = None
    exclusive_ref_solved = False

    for ext_name, ext_spec in raw_external.items():
        if not isinstance(ext_spec, dict) or "schedule" not in ext_spec:
            raise ValueError(
                f"external_schedules[{ext_name!r}] must be a dict containing 'schedule'"
            )
        is_harm_ref = _require_bool(
            ext_spec.get("harmonized_reference", False),
            f"external_schedules[{ext_name!r}].harmonized_reference",
        )
        exclusive_flows = _require_bool(
            ext_spec.get("exclusive_flows", False),
            f"external_schedules[{ext_name!r}].exclusive_flows",
        )
        spec_ref_cost_eur = ref_cost_eur
        if exclusive_flows:
            if not exclusive_ref_solved and ref_cost_eur is not None:
                exclusive_res = solve_ezcross_reference_lp(
                    {
                        "scenario": scenario,
                        "objective_mode": "cost_min",
                        "cyclic_soc": False,
                        "exclusive_flows": True,
                        "mode": "harmonized_exclusive_flows",
                    }
                )
                if exclusive_res["feasible"]:
                    exclusive_ref_cost_eur = _extract_total_cost(exclusive_res)
                exclusive_ref_solved = True
            spec_ref_cost_eur = exclusive_ref_cost_eur
        eval_res = evaluate_dispatch_schedule(
            {
                "scenario": scenario,
                "schedule": ext_spec["schedule"],
                "standing_loss_per_hour": ext_spec.get("standing_loss_per_hour", 0.0),
                "degradation_cost_eur_per_kwh": ext_spec.get(
                    "degradation_cost_eur_per_kwh", 0.0
                ),
                "charge_variable_cost_eur_per_kwh": ext_spec.get(
                    "charge_variable_cost_eur_per_kwh"
                ),
                "discharge_variable_cost_eur_per_kwh": ext_spec.get(
                    "discharge_variable_cost_eur_per_kwh"
                ),
                "demand_charge_eur_per_kw": ext_spec.get(
                    "demand_charge_eur_per_kw", 0.0
                ),
                "cyclic_soc": ext_spec.get("cyclic_soc", False),
            }
        )
        ext_cost = float(eval_res["kpis"]["total_cost_eur"])
        diff_vs_ref = (
            abs(ext_cost - spec_ref_cost_eur) if spec_ref_cost_eur is not None else None
        )
        if is_harm_ref:
            if diff_vs_ref is None or not eval_res["feasible"] or diff_vs_ref > tol_eur:
                all_ext_harmonized_ok = False
            if diff_vs_ref is not None:
                external_harmonized_diffs.append(diff_vs_ref)
        external_results[str(ext_name)] = {
            "harmonized_reference": is_harm_ref,
            "exclusive_flows": exclusive_flows,
            "feasible": eval_res["feasible"],
            "kpis": eval_res["kpis"],
            "residuals": eval_res["residuals"],
            "delta_vs_harmonized_ref_eur": (
                ext_cost - spec_ref_cost_eur if spec_ref_cost_eur is not None else None
            ),
            "abs_diff_vs_harmonized_ref_eur": diff_vs_ref,
        }

    # 5. Convention delta decomposition
    deltas = decompose_convention_deltas({"scenario": scenario})

    demand_kwh = math.fsum(
        float(scenario["dt_hours"]) * d for d in scenario["demand_kw"]
    )
    pv_kwh = math.fsum(float(scenario["dt_hours"]) * p for p in scenario["pv_kw"])
    imp_prices: list[float] = scenario["import_prices_eur_per_kwh"]
    exp_prices: list[float] = scenario["export_prices_eur_per_kwh"]

    return {
        "scenario_summary": {
            "name": scenario["name"],
            "horizon_steps": scenario["horizon_steps"],
            "dt_hours": scenario["dt_hours"],
            "total_demand_kwh": demand_kwh,
            "total_pv_kwh": pv_kwh,
            "min_import_price_eur_per_kwh": min(imp_prices),
            "max_import_price_eur_per_kwh": max(imp_prices),
            "min_export_price_eur_per_kwh": min(exp_prices),
            "max_export_price_eur_per_kwh": max(exp_prices),
            "grid_import_limit_kw": scenario["grid_import_limit_kw"],
            "grid_export_limit_kw": scenario["grid_export_limit_kw"],
            "battery": scenario["battery"],
            "native_conventions": scenario["native_conventions"],
        },
        "harmonized_tools": harmonized_tools,
        "harmonized_agreement": {
            "all_lp_feasible": lp_feasible,
            "all_lp_agree": lp_feasible and max_lp_spread <= tol_eur,
            "reference_cost_eur": ref_cost_eur,
            "exclusive_flows_reference_cost_eur": exclusive_ref_cost_eur,
            "tool_costs_eur": lp_costs,
            "max_lp_cost_spread_eur": max_lp_spread if lp_feasible else None,
            "pypsa_vs_oemof_native_diff_eur": pypsa_oemof_native_diff,
            "all_external_harmonized_agree": all_ext_harmonized_ok,
            "max_external_harmonized_diff_eur": (
                max(external_harmonized_diffs) if external_harmonized_diffs else None
            ),
            "tolerance_eur": tol_eur,
        },
        "native_tools": native_tools,
        "external_schedules": external_results,
        "convention_deltas": deltas,
    }
