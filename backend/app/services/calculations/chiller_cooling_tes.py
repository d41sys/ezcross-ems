"""ASHRAE Guideline 36 / EN 14825 commercial chiller plant & cooling TES engine.

Pure calculation module (stdlib-only, zero DB/IO imports, dict in / dict out)
modeling:
- Commercial electric chiller plant part-load efficiency (AHRI 550/590 and
  EN 14825 quadratic/cubic EIR-vs-PLR curves with minimum unloading ratio and
  auxiliary condenser/pump parasitic power).
- Ambient dry/wet-bulb temperature COP sensitivity and waterside free-cooling
  economizer operation below a configured ambient temperature threshold.
- Chilled-water (CW-TES) and ice (ITES) thermal energy storage with mode-specific
  charging COP derating (ice-making brine penalty), charge/discharge efficiencies,
  and exact exponential standby thermal gain erosion above ``soc_min``.
- Baseline (direct free-cooling + chiller, no active TES shift) vs flexible TES
  dispatch optimizing EPEX arbitrage (including negative prices), behind-the-meter
  PV self-consumption, ambient COP shifts, and billing-window peak electrical
  demand charge shaving, while guaranteeing
  ``flexible_total_cost_eur <= baseline_total_cost_eur``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

StorageType = Literal["chilled_water", "ice"]

# ---------------------------------------------------------------------------
# Module-level defaults (ASHRAE Guideline 36 / AHRI 550/590 / EN 14825)
# ---------------------------------------------------------------------------
_DEFAULT_COP_NOMINAL = 5.0
_DEFAULT_AMBIENT_RATING_C = 35.0
_DEFAULT_AMBIENT_COP_SLOPE_PER_C = 0.025
_DEFAULT_COP_MIN = 1.5
_DEFAULT_COP_MAX = 9.0
_DEFAULT_EIR_C0 = 0.08
_DEFAULT_EIR_C1 = 0.42
_DEFAULT_EIR_C2 = 0.50
_DEFAULT_EIR_C3 = 0.0
_DEFAULT_MIN_PLR = 0.15
_DEFAULT_AUX_POWER_PER_KW_TH = 0.015
_DEFAULT_AUX_STANDBY_KW = 0.0
_DEFAULT_FREE_COOLING_ENABLED = False
_DEFAULT_FREE_COOLING_MAX_TEMP_C = 10.0
_DEFAULT_FREE_COOLING_COP = 18.0
_DEFAULT_ICE_COP_FACTOR = 0.70

_DEFAULT_STORAGE_TYPE: StorageType = "chilled_water"
_DEFAULT_CAPACITY_KWH_TH = 0.0
_DEFAULT_ETA_CHARGE = 0.95
_DEFAULT_ETA_DISCHARGE = 0.95
_DEFAULT_STANDBY_GAIN_PER_HOUR = 0.005
_DEFAULT_SOC_MIN = 0.05
_DEFAULT_SOC_MAX = 0.95

_DEFAULT_STEP_HOURS = 1.0
_DEFAULT_EMISSION_FACTOR_KG_PER_KWH = 0.27
_DEFAULT_DEMAND_CHARGE_EUR_PER_KW = 0.0
_DEFAULT_ALLOW_PV_CURTAILMENT = True

# EN 14825 / Eurovent ESEER rating points: (weight, plr, ambient_temp_c)
_ESEER_POINTS: tuple[tuple[float, float, float], ...] = (
    (0.03, 1.00, 35.0),
    (0.33, 0.75, 30.0),
    (0.41, 0.50, 25.0),
    (0.23, 0.25, 20.0),
)

# AHRI 550/590 IPLV rating points: (weight, plr, ambient_temp_c)
_IPLV_POINTS: tuple[tuple[float, float, float], ...] = (
    (0.01, 1.00, 35.0),
    (0.42, 0.75, 27.0),
    (0.45, 0.50, 19.0),
    (0.12, 0.25, 13.0),
)


# ---------------------------------------------------------------------------
# Internal validated config dataclasses
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _ChillerConfig:
    q_max_kw_th: float
    cop_nominal: float
    ambient_rating_c: float
    ambient_cop_slope_per_c: float
    cop_min: float
    cop_max: float
    eir_c0: float
    eir_c1: float
    eir_c2: float
    eir_c3: float
    eir_norm: float
    min_plr: float
    aux_power_per_kw_th: float
    aux_standby_kw: float
    free_cooling_enabled: bool
    free_cooling_max_temp_c: float
    free_cooling_cop: float
    free_cooling_max_kw_th: float
    ice_cop_factor: float


@dataclass(frozen=True)
class _TESConfig:
    storage_type: StorageType
    capacity_kwh_th: float
    max_charge_kw_th: float
    max_discharge_kw_th: float
    eta_charge: float
    eta_discharge: float
    standby_gain_per_hour: float
    soc_min: float
    soc_max: float
    soc_init: float
    e_min_kwh_th: float
    e_max_kwh_th: float
    e_init_kwh_th: float
    charge_mode_factor: float


@dataclass(frozen=True)
class _SimulationInputs:
    n_steps: int
    step_hours: float
    retention: float
    loss_fraction: float
    cooling_demand_kw_th: tuple[float, ...]
    ambient_temp_c: tuple[float, ...]
    import_price_eur_per_kwh: tuple[float, ...]
    export_price_eur_per_kwh: tuple[float, ...]
    pv_kw: tuple[float, ...]
    emission_factor_kg_per_kwh: tuple[float, ...]
    demand_charge_eur_per_kw: float
    demand_charge_period_steps: int | None
    allow_pv_curtailment: bool
    chiller: _ChillerConfig
    tes: _TESConfig


@dataclass(frozen=True)
class _PrecomputedStepData:
    free_cooling_th_kw: list[float]
    free_cooling_elec_kw: list[float]
    residual_demand_kw: list[float]
    base_chiller_direct_kw: list[float]
    cop_cw: list[float]
    cop_charge: list[float]
    base_plant_elec_kw: list[float]
    base_grid_import_kw: list[float]
    base_step_cost_eur: list[float]
    dis_unit_val: list[float]
    unconstrained_chg_hi: list[float]
    unconstrained_pv_chg_cap: list[float]
    unconstrained_pv_unit_cost: list[float]
    unconstrained_grid_unit_cost: list[float]
    unconstrained_max_chg_imp_kw: list[float]


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _require_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    return value


def _require_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    allow_negative: bool = True,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) does not match expected length ({expected_len})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        num = _require_float(item, f"{name}[{idx}]")
        if not allow_negative and num < 0.0:
            raise ValueError(f"{name}[{idx}] must be >= 0, got {num}")
        out.append(num)
    return tuple(out)


def _require_scalar_or_series(
    value: Any,
    name: str,
    *,
    expected_len: int,
    allow_negative: bool = True,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes)):
        raise ValueError(f"{name} must be a finite number or sequence of numbers")
    if isinstance(value, Sequence):
        return _require_series(
            value, name, expected_len=expected_len, allow_negative=allow_negative
        )
    scalar = _require_float(value, name)
    if not allow_negative and scalar < 0.0:
        raise ValueError(f"{name} must be >= 0, got {scalar}")
    return (scalar,) * expected_len


def _validate_eir_polynomial(
    eir_c0: float,
    eir_c1: float,
    eir_c2: float,
    eir_c3: float,
    min_plr: float,
) -> float:
    norm = eir_c0 + eir_c1 + eir_c2 + eir_c3
    if norm <= 0.0:
        raise ValueError(
            f"EIR polynomial normalization sum (c0+c1+c2+c3) must be > 0, got {norm}"
        )
    # Check polynomial positivity at endpoints and any interior stationary points
    # of derivative p'(x) = c1 + 2*c2*x + 3*c3*x^2 = 0 in (min_plr, 1.0).
    check_points: list[float] = [min_plr, 1.0]
    a = 3.0 * eir_c3
    b = 2.0 * eir_c2
    c = eir_c1
    if abs(a) > 1e-15:
        disc = b * b - 4.0 * a * c
        if disc >= 0.0:
            sqrt_disc = math.sqrt(disc)
            for root in ((-b - sqrt_disc) / (2.0 * a), (-b + sqrt_disc) / (2.0 * a)):
                if min_plr < root < 1.0:
                    check_points.append(root)
    elif abs(b) > 1e-15:
        root = -c / b
        if min_plr < root < 1.0:
            check_points.append(root)

    for x in check_points:
        val = (eir_c0 + eir_c1 * x + eir_c2 * x * x + eir_c3 * x * x * x) / norm
        if val <= 0.0:
            raise ValueError(
                f"Normalized EIR-vs-PLR polynomial must be > 0 on [min_plr, 1.0], "
                f"got {val} at plr={x}"
            )
    return norm


def _pick_param(
    section: Mapping[str, Any] | None,
    payload: Mapping[str, Any],
    key: str,
    default: Any,
) -> Any:
    if section is not None and key in section:
        return section[key]
    if key in payload:
        return payload[key]
    return default


def _parse_inputs(payload: Mapping[str, Any]) -> _SimulationInputs:
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")

    if "cooling_demand_kw_th" not in payload:
        raise ValueError("cooling_demand_kw_th is required")
    if "ambient_temp_c" not in payload:
        raise ValueError("ambient_temp_c is required")
    if "import_price_eur_per_kwh" not in payload:
        raise ValueError("import_price_eur_per_kwh is required")

    cooling_demand = _require_series(
        payload["cooling_demand_kw_th"],
        "cooling_demand_kw_th",
        allow_negative=False,
    )
    n_steps = len(cooling_demand)
    ambient_temp = _require_series(
        payload["ambient_temp_c"],
        "ambient_temp_c",
        expected_len=n_steps,
        allow_negative=True,
    )
    import_price = _require_series(
        payload["import_price_eur_per_kwh"],
        "import_price_eur_per_kwh",
        expected_len=n_steps,
        allow_negative=True,
    )

    raw_export = payload.get("export_price_eur_per_kwh", 0.0)
    if raw_export is None:
        export_price: tuple[float, ...] = (0.0,) * n_steps
    else:
        export_price = _require_scalar_or_series(
            raw_export,
            "export_price_eur_per_kwh",
            expected_len=n_steps,
            allow_negative=True,
        )

    raw_pv = payload.get("pv_kw")
    if raw_pv is None:
        pv_kw: tuple[float, ...] = (0.0,) * n_steps
    else:
        pv_kw = _require_series(
            raw_pv,
            "pv_kw",
            expected_len=n_steps,
            allow_negative=False,
        )

    raw_ef = payload.get(
        "emission_factor_kg_per_kwh", _DEFAULT_EMISSION_FACTOR_KG_PER_KWH
    )
    emission_factor = _require_scalar_or_series(
        raw_ef,
        "emission_factor_kg_per_kwh",
        expected_len=n_steps,
        allow_negative=False,
    )

    step_hours = _require_float(
        payload.get("step_hours", _DEFAULT_STEP_HOURS), "step_hours"
    )
    if step_hours <= 0.0:
        raise ValueError(f"step_hours must be > 0, got {step_hours}")

    demand_charge = _require_float(
        payload.get("demand_charge_eur_per_kw", _DEFAULT_DEMAND_CHARGE_EUR_PER_KW),
        "demand_charge_eur_per_kw",
    )
    if demand_charge < 0.0:
        raise ValueError(f"demand_charge_eur_per_kw must be >= 0, got {demand_charge}")

    raw_period = payload.get("demand_charge_period_steps")
    demand_charge_period_steps: int | None
    if raw_period is None:
        demand_charge_period_steps = None
    else:
        demand_charge_period_steps = _require_positive_int(
            raw_period, "demand_charge_period_steps"
        )

    allow_pv_curtailment = _require_bool(
        payload.get("allow_pv_curtailment", _DEFAULT_ALLOW_PV_CURTAILMENT),
        "allow_pv_curtailment",
    )

    raw_chiller = payload.get("chiller")
    if raw_chiller is not None and not isinstance(raw_chiller, Mapping):
        raise ValueError("chiller must be a mapping when provided")
    chiller_sec: Mapping[str, Any] | None = raw_chiller

    raw_tes = payload.get("tes")
    if raw_tes is not None and not isinstance(raw_tes, Mapping):
        raise ValueError("tes must be a mapping when provided")
    tes_sec: Mapping[str, Any] | None = raw_tes

    raw_q_max = _pick_param(chiller_sec, payload, "q_max_kw_th", None)
    if raw_q_max is None:
        raise ValueError("q_max_kw_th is required")
    q_max_kw_th = _require_float(raw_q_max, "q_max_kw_th")
    if q_max_kw_th <= 0.0:
        raise ValueError(f"q_max_kw_th must be > 0, got {q_max_kw_th}")

    cop_nominal = _require_float(
        _pick_param(chiller_sec, payload, "cop_nominal", _DEFAULT_COP_NOMINAL),
        "cop_nominal",
    )
    ambient_rating_c = _require_float(
        _pick_param(
            chiller_sec, payload, "ambient_rating_c", _DEFAULT_AMBIENT_RATING_C
        ),
        "ambient_rating_c",
    )
    ambient_cop_slope_per_c = _require_float(
        _pick_param(
            chiller_sec,
            payload,
            "ambient_cop_slope_per_c",
            _DEFAULT_AMBIENT_COP_SLOPE_PER_C,
        ),
        "ambient_cop_slope_per_c",
    )
    cop_min = _require_float(
        _pick_param(chiller_sec, payload, "cop_min", _DEFAULT_COP_MIN), "cop_min"
    )
    cop_max = _require_float(
        _pick_param(chiller_sec, payload, "cop_max", _DEFAULT_COP_MAX), "cop_max"
    )
    if cop_min <= 0.0:
        raise ValueError(f"cop_min must be > 0, got {cop_min}")
    if cop_max < cop_min:
        raise ValueError(f"cop_max ({cop_max}) must be >= cop_min ({cop_min})")
    if not (cop_min <= cop_nominal <= cop_max):
        raise ValueError(
            f"cop_nominal ({cop_nominal}) must be within [cop_min, cop_max] "
            f"([{cop_min}, {cop_max}])"
        )
    if ambient_cop_slope_per_c < 0.0:
        raise ValueError(
            f"ambient_cop_slope_per_c must be >= 0, got {ambient_cop_slope_per_c}"
        )

    eir_c0 = _require_float(
        _pick_param(chiller_sec, payload, "eir_c0", _DEFAULT_EIR_C0), "eir_c0"
    )
    eir_c1 = _require_float(
        _pick_param(chiller_sec, payload, "eir_c1", _DEFAULT_EIR_C1), "eir_c1"
    )
    eir_c2 = _require_float(
        _pick_param(chiller_sec, payload, "eir_c2", _DEFAULT_EIR_C2), "eir_c2"
    )
    eir_c3 = _require_float(
        _pick_param(chiller_sec, payload, "eir_c3", _DEFAULT_EIR_C3), "eir_c3"
    )
    min_plr = _require_float(
        _pick_param(chiller_sec, payload, "min_plr", _DEFAULT_MIN_PLR), "min_plr"
    )
    if not (0.0 < min_plr <= 1.0):
        raise ValueError(f"min_plr must be in (0, 1], got {min_plr}")
    eir_norm = _validate_eir_polynomial(eir_c0, eir_c1, eir_c2, eir_c3, min_plr)

    aux_power_per_kw_th = _require_float(
        _pick_param(
            chiller_sec,
            payload,
            "aux_power_per_kw_th",
            _DEFAULT_AUX_POWER_PER_KW_TH,
        ),
        "aux_power_per_kw_th",
    )
    if aux_power_per_kw_th < 0.0:
        raise ValueError(f"aux_power_per_kw_th must be >= 0, got {aux_power_per_kw_th}")
    aux_standby_kw = _require_float(
        _pick_param(chiller_sec, payload, "aux_standby_kw", _DEFAULT_AUX_STANDBY_KW),
        "aux_standby_kw",
    )
    if aux_standby_kw < 0.0:
        raise ValueError(f"aux_standby_kw must be >= 0, got {aux_standby_kw}")

    free_cooling_enabled = _require_bool(
        _pick_param(
            chiller_sec,
            payload,
            "free_cooling_enabled",
            _DEFAULT_FREE_COOLING_ENABLED,
        ),
        "free_cooling_enabled",
    )
    free_cooling_max_temp_c = _require_float(
        _pick_param(
            chiller_sec,
            payload,
            "free_cooling_max_temp_c",
            _DEFAULT_FREE_COOLING_MAX_TEMP_C,
        ),
        "free_cooling_max_temp_c",
    )
    free_cooling_cop = _require_float(
        _pick_param(
            chiller_sec, payload, "free_cooling_cop", _DEFAULT_FREE_COOLING_COP
        ),
        "free_cooling_cop",
    )
    if free_cooling_cop <= 0.0:
        raise ValueError(f"free_cooling_cop must be > 0, got {free_cooling_cop}")

    raw_fc_max = _pick_param(chiller_sec, payload, "free_cooling_max_kw_th", None)
    if raw_fc_max is None:
        free_cooling_max_kw_th = q_max_kw_th
    else:
        free_cooling_max_kw_th = _require_float(raw_fc_max, "free_cooling_max_kw_th")
        if free_cooling_max_kw_th < 0.0:
            raise ValueError(
                f"free_cooling_max_kw_th must be >= 0, got {free_cooling_max_kw_th}"
            )

    ice_cop_factor = _require_float(
        _pick_param(chiller_sec, payload, "ice_cop_factor", _DEFAULT_ICE_COP_FACTOR),
        "ice_cop_factor",
    )
    if not (0.0 < ice_cop_factor <= 1.0):
        raise ValueError(f"ice_cop_factor must be in (0, 1], got {ice_cop_factor}")

    chiller_cfg = _ChillerConfig(
        q_max_kw_th=q_max_kw_th,
        cop_nominal=cop_nominal,
        ambient_rating_c=ambient_rating_c,
        ambient_cop_slope_per_c=ambient_cop_slope_per_c,
        cop_min=cop_min,
        cop_max=cop_max,
        eir_c0=eir_c0,
        eir_c1=eir_c1,
        eir_c2=eir_c2,
        eir_c3=eir_c3,
        eir_norm=eir_norm,
        min_plr=min_plr,
        aux_power_per_kw_th=aux_power_per_kw_th,
        aux_standby_kw=aux_standby_kw,
        free_cooling_enabled=free_cooling_enabled,
        free_cooling_max_temp_c=free_cooling_max_temp_c,
        free_cooling_cop=free_cooling_cop,
        free_cooling_max_kw_th=free_cooling_max_kw_th,
        ice_cop_factor=ice_cop_factor,
    )

    raw_storage_type = _pick_param(
        tes_sec, payload, "storage_type", _DEFAULT_STORAGE_TYPE
    )
    if raw_storage_type not in ("chilled_water", "ice"):
        raise ValueError(
            f"storage_type must be 'chilled_water' or 'ice', got {raw_storage_type!r}"
        )
    storage_type: StorageType = raw_storage_type

    capacity_kwh_th = _require_float(
        _pick_param(tes_sec, payload, "capacity_kwh_th", _DEFAULT_CAPACITY_KWH_TH),
        "capacity_kwh_th",
    )
    if capacity_kwh_th < 0.0:
        raise ValueError(f"capacity_kwh_th must be >= 0, got {capacity_kwh_th}")

    default_rate = q_max_kw_th if capacity_kwh_th > 0.0 else 0.0
    max_charge_kw_th = _require_float(
        _pick_param(tes_sec, payload, "max_charge_kw_th", default_rate),
        "max_charge_kw_th",
    )
    if max_charge_kw_th < 0.0:
        raise ValueError(f"max_charge_kw_th must be >= 0, got {max_charge_kw_th}")

    max_discharge_kw_th = _require_float(
        _pick_param(tes_sec, payload, "max_discharge_kw_th", default_rate),
        "max_discharge_kw_th",
    )
    if max_discharge_kw_th < 0.0:
        raise ValueError(f"max_discharge_kw_th must be >= 0, got {max_discharge_kw_th}")

    eta_charge = _require_float(
        _pick_param(tes_sec, payload, "eta_charge", _DEFAULT_ETA_CHARGE),
        "eta_charge",
    )
    if not (0.0 < eta_charge <= 1.0):
        raise ValueError(f"eta_charge must be in (0, 1], got {eta_charge}")

    eta_discharge = _require_float(
        _pick_param(tes_sec, payload, "eta_discharge", _DEFAULT_ETA_DISCHARGE),
        "eta_discharge",
    )
    if not (0.0 < eta_discharge <= 1.0):
        raise ValueError(f"eta_discharge must be in (0, 1], got {eta_discharge}")

    standby_gain_per_hour = _require_float(
        _pick_param(
            tes_sec, payload, "standby_gain_per_hour", _DEFAULT_STANDBY_GAIN_PER_HOUR
        ),
        "standby_gain_per_hour",
    )
    if not (0.0 <= standby_gain_per_hour < 1.0):
        raise ValueError(
            f"standby_gain_per_hour must be in [0, 1), got {standby_gain_per_hour}"
        )

    soc_min = _require_float(
        _pick_param(tes_sec, payload, "soc_min", _DEFAULT_SOC_MIN), "soc_min"
    )
    soc_max = _require_float(
        _pick_param(tes_sec, payload, "soc_max", _DEFAULT_SOC_MAX), "soc_max"
    )
    if not (0.0 <= soc_min <= 1.0):
        raise ValueError(f"soc_min must be in [0, 1], got {soc_min}")
    if not (0.0 <= soc_max <= 1.0):
        raise ValueError(f"soc_max must be in [0, 1], got {soc_max}")
    if soc_min > soc_max:
        raise ValueError(f"soc_min ({soc_min}) must be <= soc_max ({soc_max})")

    raw_soc_init = _pick_param(tes_sec, payload, "soc_init", soc_min)
    soc_init = _require_float(raw_soc_init, "soc_init")
    if not (soc_min <= soc_init <= soc_max):
        raise ValueError(
            f"soc_init ({soc_init}) must be within [soc_min, soc_max] "
            f"([{soc_min}, {soc_max}])"
        )

    charge_mode_factor = ice_cop_factor if storage_type == "ice" else 1.0
    tes_cfg = _TESConfig(
        storage_type=storage_type,
        capacity_kwh_th=capacity_kwh_th,
        max_charge_kw_th=max_charge_kw_th,
        max_discharge_kw_th=max_discharge_kw_th,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        standby_gain_per_hour=standby_gain_per_hour,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_init=soc_init,
        e_min_kwh_th=soc_min * capacity_kwh_th,
        e_max_kwh_th=soc_max * capacity_kwh_th,
        e_init_kwh_th=soc_init * capacity_kwh_th,
        charge_mode_factor=charge_mode_factor,
    )

    if standby_gain_per_hour == 0.0:
        retention = 1.0
        loss_fraction = 0.0
    else:
        log_ret = step_hours * math.log1p(-standby_gain_per_hour)
        retention = math.exp(log_ret)
        loss_fraction = -math.expm1(log_ret)

    return _SimulationInputs(
        n_steps=n_steps,
        step_hours=step_hours,
        retention=retention,
        loss_fraction=loss_fraction,
        cooling_demand_kw_th=cooling_demand,
        ambient_temp_c=ambient_temp,
        import_price_eur_per_kwh=import_price,
        export_price_eur_per_kwh=export_price,
        pv_kw=pv_kw,
        emission_factor_kg_per_kwh=emission_factor,
        demand_charge_eur_per_kw=demand_charge,
        demand_charge_period_steps=demand_charge_period_steps,
        allow_pv_curtailment=allow_pv_curtailment,
        chiller=chiller_cfg,
        tes=tes_cfg,
    )


# ---------------------------------------------------------------------------
# Public chiller physics functions (AHRI 550/590 & EN 14825)
# ---------------------------------------------------------------------------
def evaluate_chiller_cop(
    ambient_temp_c: float,
    *,
    cop_nominal: float = _DEFAULT_COP_NOMINAL,
    ambient_rating_c: float = _DEFAULT_AMBIENT_RATING_C,
    ambient_cop_slope_per_c: float = _DEFAULT_AMBIENT_COP_SLOPE_PER_C,
    cop_min: float = _DEFAULT_COP_MIN,
    cop_max: float = _DEFAULT_COP_MAX,
    mode_factor: float = 1.0,
) -> float:
    """Compute ambient-adjusted full-load chiller COP (dimensionless).

    Args:
        ambient_temp_c: Outdoor dry-bulb or wet-bulb temperature (°C).
        cop_nominal: Full-load rated COP at ``ambient_rating_c`` (kW_th / kW_e).
        ambient_rating_c: Rating ambient temperature (°C).
        ambient_cop_slope_per_c: Relative COP degradation per °C above rating (1/°C).
        cop_min: Lower bound for chilled-water full-load COP.
        cop_max: Upper bound for chilled-water full-load COP.
        mode_factor: Operating mode multiplier (``1.0`` for chilled water,
            ``ice_cop_factor`` in ``(0, 1]`` for ice-making brine mode).

    Returns:
        Full-load COP in the requested operating mode (kW_th / kW_e).
    """
    t_amb = _require_float(ambient_temp_c, "ambient_temp_c")
    c_nom = _require_float(cop_nominal, "cop_nominal")
    t_rat = _require_float(ambient_rating_c, "ambient_rating_c")
    slope = _require_float(ambient_cop_slope_per_c, "ambient_cop_slope_per_c")
    c_min = _require_float(cop_min, "cop_min")
    c_max = _require_float(cop_max, "cop_max")
    m_fac = _require_float(mode_factor, "mode_factor")

    if c_min <= 0.0 or c_max < c_min:
        raise ValueError(f"Invalid COP bounds: cop_min={c_min}, cop_max={c_max}")
    if not (c_min <= c_nom <= c_max):
        raise ValueError(f"cop_nominal ({c_nom}) must lie in [{c_min}, {c_max}]")
    if slope < 0.0:
        raise ValueError(f"ambient_cop_slope_per_c must be >= 0, got {slope}")
    if not (0.0 < m_fac <= 1.0):
        raise ValueError(f"mode_factor must be in (0, 1], got {m_fac}")

    cop_raw = c_nom * (1.0 - slope * (t_amb - t_rat))
    cop_cw = min(c_max, max(c_min, cop_raw))
    return cop_cw * m_fac


def evaluate_chiller_eir_factor(
    plr: float,
    *,
    eir_c0: float = _DEFAULT_EIR_C0,
    eir_c1: float = _DEFAULT_EIR_C1,
    eir_c2: float = _DEFAULT_EIR_C2,
    eir_c3: float = _DEFAULT_EIR_C3,
    min_plr: float = _DEFAULT_MIN_PLR,
) -> float:
    """Compute normalized part-load EIR-vs-PLR electrical power ratio.

    Evaluates ``(c0 + c1*x + c2*x^2 + c3*x^3) / (c0 + c1 + c2 + c3)`` at
    ``x = max(min_plr, min(1.0, plr))`` so that ``plr = 1.0`` returns ``1.0``
    and ``plr = 0.0`` returns ``0.0``.

    Args:
        plr: Chiller part-load ratio in ``[0.0, 1.0]`` (dimensionless).
        eir_c0: Constant polynomial coefficient.
        eir_c1: Linear polynomial coefficient.
        eir_c2: Quadratic polynomial coefficient.
        eir_c3: Cubic polynomial coefficient.
        min_plr: Minimum continuous unloading ratio in ``(0, 1]``.

    Returns:
        Normalized full-load electrical power fraction (dimensionless).
    """
    plr_val = _require_float(plr, "plr")
    c0 = _require_float(eir_c0, "eir_c0")
    c1 = _require_float(eir_c1, "eir_c1")
    c2 = _require_float(eir_c2, "eir_c2")
    c3 = _require_float(eir_c3, "eir_c3")
    m_plr = _require_float(min_plr, "min_plr")
    if not (0.0 <= plr_val <= 1.0):
        raise ValueError(f"plr must be in [0, 1], got {plr_val}")
    if not (0.0 < m_plr <= 1.0):
        raise ValueError(f"min_plr must be in (0, 1], got {m_plr}")
    norm = _validate_eir_polynomial(c0, c1, c2, c3, m_plr)
    if plr_val == 0.0:
        return 0.0
    x = max(m_plr, min(1.0, plr_val))
    return (c0 + c1 * x + c2 * x * x + c3 * x * x * x) / norm


def _chiller_elec_fast(
    q_direct_kw_th: float,
    q_charge_kw_th: float,
    cop_cw: float,
    cop_charge: float,
    cfg: _ChillerConfig,
) -> float:
    """Fast internal chiller electrical power (kW_e) without re-validation."""
    q_tot = q_direct_kw_th + q_charge_kw_th
    if q_tot <= 0.0:
        return 0.0
    plr = q_tot / cfg.q_max_kw_th
    if plr > 1.0:
        plr = 1.0
    if plr < cfg.min_plr:
        x = cfg.min_plr
        cycling_ratio = plr / cfg.min_plr
    else:
        x = plr
        cycling_ratio = 1.0
    eir_factor = (
        cfg.eir_c0 + cfg.eir_c1 * x + cfg.eir_c2 * x * x + cfg.eir_c3 * x * x * x
    ) / cfg.eir_norm
    base_full_elec = q_direct_kw_th / cop_cw + q_charge_kw_th / cop_charge
    return base_full_elec * (eir_factor * cycling_ratio / plr)


def evaluate_chiller_electrical_kw(
    q_direct_kw_th: float,
    q_charge_kw_th: float,
    *,
    q_max_kw_th: float,
    cop_cw: float,
    cop_charge: float | None = None,
    eir_c0: float = _DEFAULT_EIR_C0,
    eir_c1: float = _DEFAULT_EIR_C1,
    eir_c2: float = _DEFAULT_EIR_C2,
    eir_c3: float = _DEFAULT_EIR_C3,
    min_plr: float = _DEFAULT_MIN_PLR,
) -> float:
    """Compute chiller compressor electrical power (kW_e) for direct + TES loads.

    Args:
        q_direct_kw_th: Direct chilled-water cooling output (kW_th, >= 0).
        q_charge_kw_th: TES charging cooling output (kW_th, >= 0).
        q_max_kw_th: Rated plant thermal cooling capacity (kW_th, > 0).
        cop_cw: Full-load chilled-water COP at current ambient temperature.
        cop_charge: Full-load TES charging COP (defaults to ``cop_cw``).
        eir_c0: Constant EIR-vs-PLR polynomial coefficient.
        eir_c1: Linear EIR-vs-PLR polynomial coefficient.
        eir_c2: Quadratic EIR-vs-PLR polynomial coefficient.
        eir_c3: Cubic EIR-vs-PLR polynomial coefficient.
        min_plr: Minimum continuous unloading ratio in ``(0, 1]``.

    Returns:
        Chiller electrical input power (kW_e).
    """
    q_dir = _require_float(q_direct_kw_th, "q_direct_kw_th")
    q_chg = _require_float(q_charge_kw_th, "q_charge_kw_th")
    q_max = _require_float(q_max_kw_th, "q_max_kw_th")
    c_cw = _require_float(cop_cw, "cop_cw")
    c_chg = c_cw if cop_charge is None else _require_float(cop_charge, "cop_charge")
    c0 = _require_float(eir_c0, "eir_c0")
    c1 = _require_float(eir_c1, "eir_c1")
    c2 = _require_float(eir_c2, "eir_c2")
    c3 = _require_float(eir_c3, "eir_c3")
    m_plr = _require_float(min_plr, "min_plr")

    if q_dir < 0.0 or q_chg < 0.0:
        raise ValueError("q_direct_kw_th and q_charge_kw_th must be >= 0")
    if q_max <= 0.0:
        raise ValueError(f"q_max_kw_th must be > 0, got {q_max}")
    if q_dir + q_chg > q_max + max(1e-12, 1e-9 * q_max):
        raise ValueError(
            f"Combined thermal output ({q_dir + q_chg}) exceeds q_max_kw_th ({q_max})"
        )
    if c_cw <= 0.0 or c_chg <= 0.0:
        raise ValueError("cop_cw and cop_charge must be > 0")
    if not (0.0 < m_plr <= 1.0):
        raise ValueError(f"min_plr must be in (0, 1], got {m_plr}")
    norm = _validate_eir_polynomial(c0, c1, c2, c3, m_plr)

    q_tot = q_dir + q_chg
    if q_tot <= 0.0:
        return 0.0
    plr = min(1.0, q_tot / q_max)
    if plr < m_plr:
        x = m_plr
        cycling_ratio = plr / m_plr
    else:
        x = plr
        cycling_ratio = 1.0
    eir_factor = (c0 + c1 * x + c2 * x * x + c3 * x * x * x) / norm
    return (q_dir / c_cw + q_chg / c_chg) * (eir_factor * cycling_ratio / plr)


def _compute_weighted_seasonal_rating(
    cfg: _ChillerConfig,
    points: tuple[tuple[float, float, float], ...],
) -> float:
    terms: list[float] = []
    for weight, plr, temp_c in points:
        cop_full = min(
            cfg.cop_max,
            max(
                cfg.cop_min,
                cfg.cop_nominal
                * (1.0 - cfg.ambient_cop_slope_per_c * (temp_c - cfg.ambient_rating_c)),
            ),
        )
        q_th = plr * cfg.q_max_kw_th
        p_elec = _chiller_elec_fast(q_th, 0.0, cop_full, cop_full, cfg)
        cop_pt = q_th / p_elec if p_elec > 0.0 else cop_full
        terms.append(weight * cop_pt)
    return math.fsum(terms)


def calculate_rated_eseer(
    *,
    cop_nominal: float = _DEFAULT_COP_NOMINAL,
    ambient_rating_c: float = _DEFAULT_AMBIENT_RATING_C,
    ambient_cop_slope_per_c: float = _DEFAULT_AMBIENT_COP_SLOPE_PER_C,
    cop_min: float = _DEFAULT_COP_MIN,
    cop_max: float = _DEFAULT_COP_MAX,
    eir_c0: float = _DEFAULT_EIR_C0,
    eir_c1: float = _DEFAULT_EIR_C1,
    eir_c2: float = _DEFAULT_EIR_C2,
    eir_c3: float = _DEFAULT_EIR_C3,
    min_plr: float = _DEFAULT_MIN_PLR,
) -> float:
    """Compute EN 14825 / Eurovent rated ESEER for the configured chiller curve.

    Weights part-load efficiency at (100% @ 35°C, 75% @ 30°C, 50% @ 25°C,
    25% @ 20°C) with Eurovent weights (0.03, 0.33, 0.41, 0.23).
    """
    c_nom = _require_float(cop_nominal, "cop_nominal")
    t_rat = _require_float(ambient_rating_c, "ambient_rating_c")
    slope = _require_float(ambient_cop_slope_per_c, "ambient_cop_slope_per_c")
    c_min = _require_float(cop_min, "cop_min")
    c_max = _require_float(cop_max, "cop_max")
    c0 = _require_float(eir_c0, "eir_c0")
    c1 = _require_float(eir_c1, "eir_c1")
    c2 = _require_float(eir_c2, "eir_c2")
    c3 = _require_float(eir_c3, "eir_c3")
    m_plr = _require_float(min_plr, "min_plr")
    if c_min <= 0.0 or c_max < c_min or not (c_min <= c_nom <= c_max):
        raise ValueError("Invalid COP parameters")
    if slope < 0.0:
        raise ValueError("ambient_cop_slope_per_c must be >= 0")
    if not (0.0 < m_plr <= 1.0):
        raise ValueError("min_plr must be in (0, 1]")
    norm = _validate_eir_polynomial(c0, c1, c2, c3, m_plr)
    cfg = _ChillerConfig(
        q_max_kw_th=100.0,
        cop_nominal=c_nom,
        ambient_rating_c=t_rat,
        ambient_cop_slope_per_c=slope,
        cop_min=c_min,
        cop_max=c_max,
        eir_c0=c0,
        eir_c1=c1,
        eir_c2=c2,
        eir_c3=c3,
        eir_norm=norm,
        min_plr=m_plr,
        aux_power_per_kw_th=0.0,
        aux_standby_kw=0.0,
        free_cooling_enabled=False,
        free_cooling_max_temp_c=10.0,
        free_cooling_cop=18.0,
        free_cooling_max_kw_th=100.0,
        ice_cop_factor=1.0,
    )
    return _compute_weighted_seasonal_rating(cfg, _ESEER_POINTS)


# ---------------------------------------------------------------------------
# Precomputation and exact simulation kernel
# ---------------------------------------------------------------------------
def _step_electrical_and_cost(
    q_direct_kw_th: float,
    q_charge_kw_th: float,
    free_cooling_elec_kw: float,
    cop_cw: float,
    cop_charge: float,
    pv_kw: float,
    import_price: float,
    export_price: float,
    step_hours: float,
    allow_pv_curtailment: bool,
    cfg: _ChillerConfig,
) -> tuple[float, float, float, float, float, float]:
    """Return (chiller_e, aux_e, imp, exp, curt, energy_cost_eur)."""
    q_tot = q_direct_kw_th + q_charge_kw_th
    if q_tot <= 0.0:
        chiller_e = 0.0
        aux_e = cfg.aux_standby_kw
    else:
        plr = q_tot / cfg.q_max_kw_th
        if plr > 1.0:
            plr = 1.0
        if plr < cfg.min_plr:
            x = cfg.min_plr
            cycling_ratio = plr / cfg.min_plr
        else:
            x = plr
            cycling_ratio = 1.0
        eir_factor = (
            cfg.eir_c0 + cfg.eir_c1 * x + cfg.eir_c2 * x * x + cfg.eir_c3 * x * x * x
        ) / cfg.eir_norm
        chiller_e = (q_direct_kw_th / cop_cw + q_charge_kw_th / cop_charge) * (
            eir_factor * cycling_ratio / plr
        )
        aux_e = cfg.aux_standby_kw + cfg.aux_power_per_kw_th * q_tot

    net_kw = chiller_e + free_cooling_elec_kw + aux_e - pv_kw
    if net_kw >= 0.0:
        grid_imp = net_kw
        grid_exp = 0.0
        pv_curt = 0.0
    else:
        surplus = -net_kw
        grid_imp = 0.0
        if allow_pv_curtailment and export_price < 0.0:
            grid_exp = 0.0
            pv_curt = surplus
        else:
            grid_exp = surplus
            pv_curt = 0.0
    energy_cost = (grid_imp * import_price - grid_exp * export_price) * step_hours
    return chiller_e, aux_e, grid_imp, grid_exp, pv_curt, energy_cost


def _solve_max_q_direct_for_elec_limit(
    q_upper: float,
    max_plant_elec_kw: float,
    fc_elec_kw: float,
    cop_cw: float,
    cop_charge: float,
    cfg: _ChillerConfig,
) -> float:
    """Largest q_direct in [0, q_upper] with plant_elec <= max_plant_elec_kw."""
    avail = max_plant_elec_kw - fc_elec_kw - cfg.aux_standby_kw
    if avail <= 0.0 or q_upper <= 0.0:
        return 0.0
    p_hi = (
        _chiller_elec_fast(q_upper, 0.0, cop_cw, cop_charge, cfg)
        + cfg.aux_power_per_kw_th * q_upper
    )
    if p_hi <= avail:
        return q_upper
    lo = 0.0
    hi = q_upper
    for _ in range(7):
        mid = 0.5 * (lo + hi)
        p_mid = (
            _chiller_elec_fast(mid, 0.0, cop_cw, cop_charge, cfg)
            + cfg.aux_power_per_kw_th * mid
        )
        if p_mid <= avail:
            lo = mid
        else:
            hi = mid
    return lo


def _solve_max_q_charge_for_elec_limit(
    q_direct: float,
    q_charge_upper: float,
    max_plant_elec_kw: float,
    fc_elec_kw: float,
    cop_cw: float,
    cop_charge: float,
    cfg: _ChillerConfig,
) -> float:
    """Largest q_charge in [0, q_charge_upper] with plant_elec <= max_plant_elec_kw."""
    if q_charge_upper <= 0.0:
        return 0.0
    avail = max_plant_elec_kw - fc_elec_kw - cfg.aux_standby_kw
    p_zero = (
        _chiller_elec_fast(q_direct, 0.0, cop_cw, cop_charge, cfg)
        + cfg.aux_power_per_kw_th * q_direct
    )
    if p_zero >= avail:
        return 0.0
    p_hi = _chiller_elec_fast(
        q_direct, q_charge_upper, cop_cw, cop_charge, cfg
    ) + cfg.aux_power_per_kw_th * (q_direct + q_charge_upper)
    if p_hi <= avail:
        return q_charge_upper
    lo = 0.0
    hi = q_charge_upper
    for _ in range(7):
        mid = 0.5 * (lo + hi)
        p_mid = _chiller_elec_fast(
            q_direct, mid, cop_cw, cop_charge, cfg
        ) + cfg.aux_power_per_kw_th * (q_direct + mid)
        if p_mid <= avail:
            lo = mid
        else:
            hi = mid
    return lo


def _precompute_step_data(inp: _SimulationInputs) -> _PrecomputedStepData:
    n = inp.n_steps
    dt = inp.step_hours
    cfg = inp.chiller
    tes = inp.tes
    mode_fac = tes.charge_mode_factor
    inv_fc_cop = 1.0 / cfg.free_cooling_cop

    free_cooling: list[float] = [0.0] * n
    free_cooling_elec: list[float] = [0.0] * n
    residual_demand: list[float] = [0.0] * n
    base_direct: list[float] = [0.0] * n
    cop_cw_list: list[float] = [0.0] * n
    cop_chg_list: list[float] = [0.0] * n
    base_plant_elec: list[float] = [0.0] * n
    base_grid_imp: list[float] = [0.0] * n
    base_step_cost: list[float] = [0.0] * n
    dis_unit_val: list[float] = [0.0] * n
    unc_chg_hi: list[float] = [0.0] * n
    unc_pv_cap: list[float] = [0.0] * n
    unc_pv_cost: list[float] = [0.0] * n
    unc_grid_cost: list[float] = [0.0] * n
    unc_max_chg_imp: list[float] = [0.0] * n

    has_tes = (
        tes.capacity_kwh_th > 0.0 and (tes.e_max_kwh_th - tes.e_min_kwh_th) > 1e-12
    )

    for t in range(n):
        t_amb = inp.ambient_temp_c[t]
        cop_raw = cfg.cop_nominal * (
            1.0 - cfg.ambient_cop_slope_per_c * (t_amb - cfg.ambient_rating_c)
        )
        c_cw = min(cfg.cop_max, max(cfg.cop_min, cop_raw))
        c_chg = c_cw * mode_fac
        cop_cw_list[t] = c_cw
        cop_chg_list[t] = c_chg

        dem = inp.cooling_demand_kw_th[t]
        if cfg.free_cooling_enabled and t_amb <= cfg.free_cooling_max_temp_c:
            fc = min(dem, cfg.free_cooling_max_kw_th)
            fc_e = fc * inv_fc_cop
        else:
            fc = 0.0
            fc_e = 0.0
        res = dem - fc
        q_dir = min(res, cfg.q_max_kw_th)
        free_cooling[t] = fc
        free_cooling_elec[t] = fc_e
        residual_demand[t] = res
        base_direct[t] = q_dir

        pv_t = inp.pv_kw[t]
        imp_p = inp.import_price_eur_per_kwh[t]
        exp_p = inp.export_price_eur_per_kwh[t]

        ch_e, aux_e, imp, _, _, e_cost = _step_electrical_and_cost(
            q_dir,
            0.0,
            fc_e,
            c_cw,
            c_chg,
            pv_t,
            imp_p,
            exp_p,
            dt,
            inp.allow_pv_curtailment,
            cfg,
        )
        plant_e = ch_e + fc_e + aux_e
        base_plant_elec[t] = plant_e
        base_grid_imp[t] = imp
        base_step_cost[t] = e_cost

        if not has_tes:
            continue

        if res > 0.0 and tes.max_discharge_kw_th > 0.0:
            d_probe = min(res, tes.max_discharge_kw_th)
            q_dir_after = min(max(0.0, res - d_probe), cfg.q_max_kw_th)
            _, _, _, _, _, cost_after = _step_electrical_and_cost(
                q_dir_after,
                0.0,
                fc_e,
                c_cw,
                c_chg,
                pv_t,
                imp_p,
                exp_p,
                dt,
                inp.allow_pv_curtailment,
                cfg,
            )
            dis_unit_val[t] = (e_cost - cost_after) / (d_probe * dt)

        chg_hi = min(max(0.0, cfg.q_max_kw_th - q_dir), tes.max_charge_kw_th)
        unc_chg_hi[t] = chg_hi
        if chg_hi > 0.0:
            _, _, imp_full, _, _, cost_full = _step_electrical_and_cost(
                q_dir,
                chg_hi,
                fc_e,
                c_cw,
                c_chg,
                pv_t,
                imp_p,
                exp_p,
                dt,
                inp.allow_pv_curtailment,
                cfg,
            )
            unc_max_chg_imp[t] = imp_full
            if pv_t > plant_e + 1e-12:
                q_pv = _solve_max_q_charge_for_elec_limit(
                    q_dir, chg_hi, pv_t, fc_e, c_cw, c_chg, cfg
                )
            else:
                q_pv = 0.0
            q_grid = max(0.0, chg_hi - q_pv)
            unc_pv_cap[t] = q_pv

            if q_pv > 1e-12:
                _, _, _, _, _, c_pv = _step_electrical_and_cost(
                    q_dir,
                    q_pv,
                    fc_e,
                    c_cw,
                    c_chg,
                    pv_t,
                    imp_p,
                    exp_p,
                    dt,
                    inp.allow_pv_curtailment,
                    cfg,
                )
                unc_pv_cost[t] = (c_pv - e_cost) / (q_pv * dt)
            else:
                c_pv = e_cost

            if q_grid > 1e-12:
                unc_grid_cost[t] = (cost_full - c_pv) / (q_grid * dt)
        else:
            unc_max_chg_imp[t] = imp

    return _PrecomputedStepData(
        free_cooling_th_kw=free_cooling,
        free_cooling_elec_kw=free_cooling_elec,
        residual_demand_kw=residual_demand,
        base_chiller_direct_kw=base_direct,
        cop_cw=cop_cw_list,
        cop_charge=cop_chg_list,
        base_plant_elec_kw=base_plant_elec,
        base_grid_import_kw=base_grid_imp,
        base_step_cost_eur=base_step_cost,
        dis_unit_val=dis_unit_val,
        unconstrained_chg_hi=unc_chg_hi,
        unconstrained_pv_chg_cap=unc_pv_cap,
        unconstrained_pv_unit_cost=unc_pv_cost,
        unconstrained_grid_unit_cost=unc_grid_cost,
        unconstrained_max_chg_imp_kw=unc_max_chg_imp,
    )


def _billing_windows(n_steps: int, period_steps: int | None) -> list[tuple[int, int]]:
    if period_steps is None or period_steps >= n_steps:
        return [(0, n_steps)]
    return [
        (start, min(n_steps, start + period_steps))
        for start in range(0, n_steps, period_steps)
    ]


def _compute_demand_charge_cost(
    grid_import_kw: Sequence[float],
    demand_charge_eur_per_kw: float,
    period_steps: int | None,
) -> float:
    if demand_charge_eur_per_kw <= 0.0 or not grid_import_kw:
        return 0.0
    window_charges: list[float] = []
    for start, end in _billing_windows(len(grid_import_kw), period_steps):
        peak = max(grid_import_kw[start:end])
        window_charges.append(peak * demand_charge_eur_per_kw)
    return math.fsum(window_charges)


def _simulate_schedule(
    inp: _SimulationInputs,
    pre: _PrecomputedStepData,
    planned_charge_kw: Sequence[float],
    planned_discharge_kw: Sequence[float],
    *,
    rated_eseer: float,
) -> dict[str, Any]:
    """Execute exact forward simulation enforcing all physical constraints."""
    n = inp.n_steps
    dt = inp.step_hours
    cfg = inp.chiller
    tes = inp.tes
    cap = tes.capacity_kwh_th
    e_min = tes.e_min_kwh_th
    e_max = tes.e_max_kwh_th
    eta_c = tes.eta_charge
    eta_d = tes.eta_discharge
    loss_frac = inp.loss_fraction

    chiller_direct_s: list[float] = [0.0] * n
    free_cooling_s: list[float] = [0.0] * n
    tes_charge_s: list[float] = [0.0] * n
    tes_discharge_s: list[float] = [0.0] * n
    unmet_s: list[float] = [0.0] * n
    tes_energy_s: list[float] = [0.0] * (n + 1)
    tes_soc_s: list[float] = [0.0] * (n + 1)
    tes_standby_s: list[float] = [0.0] * n
    chiller_plr_s: list[float] = [0.0] * n
    chiller_elec_s: list[float] = [0.0] * n
    fc_elec_s: list[float] = [0.0] * n
    aux_elec_s: list[float] = [0.0] * n
    grid_imp_s: list[float] = [0.0] * n
    grid_exp_s: list[float] = [0.0] * n
    pv_curt_s: list[float] = [0.0] * n
    step_cost_s: list[float] = [0.0] * n

    e_curr = tes.e_init_kwh_th
    tes_energy_s[0] = e_curr
    tes_soc_s[0] = e_curr / cap if cap > 0.0 else tes.soc_init

    max_cool_err = 0.0
    max_elec_err = 0.0
    tes_step_deltas: list[float] = [0.0] * n
    co2_step_kg: list[float] = [0.0] * n
    clamp_eps = max(1e-12, 1e-12 * max(cap, 1.0))

    for t in range(n):
        dem = inp.cooling_demand_kw_th[t]
        fc = pre.free_cooling_th_kw[t]
        fc_e = pre.free_cooling_elec_kw[t]
        res = pre.residual_demand_kw[t]

        # Standby thermal gain erodes stored cooling energy above e_min
        standby_loss = max(0.0, e_curr - e_min) * loss_frac
        e_after_loss = e_curr - standby_loss

        p_dis = planned_discharge_kw[t]
        p_chg = planned_charge_kw[t]
        if p_dis > 0.0 and p_chg > 0.0:
            if p_dis >= p_chg:
                p_chg = 0.0
            else:
                p_dis = 0.0

        if cap > 0.0 and p_dis > 0.0:
            avail_dis_kw = max(0.0, (e_after_loss - e_min) * eta_d / dt)
            dis = min(p_dis, res, tes.max_discharge_kw_th, avail_dis_kw)
        else:
            dis = 0.0

        rem_after_tes = res - dis
        q_dir = min(rem_after_tes, cfg.q_max_kw_th)
        unmet = rem_after_tes - q_dir

        if cap > 0.0 and dis == 0.0 and p_chg > 0.0:
            avail_chg_kw = max(0.0, (e_max - e_after_loss) / (eta_c * dt))
            chg = min(
                p_chg,
                max(0.0, cfg.q_max_kw_th - q_dir),
                tes.max_charge_kw_th,
                avail_chg_kw,
            )
        else:
            chg = 0.0

        net_tes_delta = (chg * eta_c - dis / eta_d) * dt - standby_loss
        e_next = e_curr + net_tes_delta
        if e_next < e_min and (e_min - e_next) <= clamp_eps:
            e_next = e_min
        elif e_next > e_max and (e_next - e_max) <= clamp_eps:
            e_next = e_max

        ch_e, aux_e, imp, exp, curt, e_cost = _step_electrical_and_cost(
            q_dir,
            chg,
            fc_e,
            pre.cop_cw[t],
            pre.cop_charge[t],
            inp.pv_kw[t],
            inp.import_price_eur_per_kwh[t],
            inp.export_price_eur_per_kwh[t],
            dt,
            inp.allow_pv_curtailment,
            cfg,
        )

        chiller_direct_s[t] = q_dir
        free_cooling_s[t] = fc
        tes_charge_s[t] = chg
        tes_discharge_s[t] = dis
        unmet_s[t] = unmet
        tes_standby_s[t] = standby_loss
        tes_energy_s[t + 1] = e_next
        tes_soc_s[t + 1] = e_next / cap if cap > 0.0 else tes.soc_init
        chiller_plr_s[t] = (q_dir + chg) / cfg.q_max_kw_th
        chiller_elec_s[t] = ch_e
        fc_elec_s[t] = fc_e
        aux_elec_s[t] = aux_e
        grid_imp_s[t] = imp
        grid_exp_s[t] = exp
        pv_curt_s[t] = curt
        step_cost_s[t] = e_cost
        tes_step_deltas[t] = net_tes_delta
        co2_step_kg[t] = imp * inp.emission_factor_kg_per_kwh[t] * dt

        cool_err = abs((q_dir + fc + dis + unmet) - dem)
        if cool_err > max_cool_err:
            max_cool_err = cool_err

        elec_err = abs((imp - exp + inp.pv_kw[t]) - (ch_e + fc_e + aux_e + curt))
        if elec_err > max_elec_err:
            max_elec_err = elec_err

        e_curr = e_next

    # Multi-step aggregations strictly via math.fsum
    total_demand_kwh = math.fsum(inp.cooling_demand_kw_th) * dt
    chiller_direct_kwh = math.fsum(chiller_direct_s) * dt
    free_cooling_kwh = math.fsum(free_cooling_s) * dt
    tes_charge_kwh = math.fsum(tes_charge_s) * dt
    tes_discharge_kwh = math.fsum(tes_discharge_s) * dt
    tes_standby_kwh = math.fsum(tes_standby_s) * dt
    unmet_kwh = math.fsum(unmet_s) * dt
    total_served_kwh = math.fsum(
        (chiller_direct_kwh, free_cooling_kwh, tes_discharge_kwh)
    )

    chiller_elec_kwh = math.fsum(chiller_elec_s) * dt
    fc_elec_kwh = math.fsum(fc_elec_s) * dt
    aux_elec_kwh = math.fsum(aux_elec_s) * dt
    total_plant_elec_kwh = math.fsum((chiller_elec_kwh, fc_elec_kwh, aux_elec_kwh))

    grid_imp_kwh = math.fsum(grid_imp_s) * dt
    grid_exp_kwh = math.fsum(grid_exp_s) * dt
    pv_curt_kwh = math.fsum(pv_curt_s) * dt
    peak_imp_kw = max(grid_imp_s) if grid_imp_s else 0.0

    energy_cost_eur = math.fsum(step_cost_s)
    demand_charge_cost_eur = _compute_demand_charge_cost(
        grid_imp_s, inp.demand_charge_eur_per_kw, inp.demand_charge_period_steps
    )
    total_cost_eur = energy_cost_eur + demand_charge_cost_eur
    co2_kg = math.fsum(co2_step_kg)
    seasonal_cop = (
        total_served_kwh / total_plant_elec_kwh if total_plant_elec_kwh > 0.0 else 0.0
    )

    # Capacity-scaled conservation tolerances
    cool_scale = max(
        cfg.q_max_kw_th,
        max(inp.cooling_demand_kw_th),
        tes.max_charge_kw_th,
        tes.max_discharge_kw_th,
        1.0,
    )
    cool_tol = max(1e-12, 1e-9 * cool_scale)

    elec_scale = max(
        cfg.q_max_kw_th / cfg.cop_min,
        max(inp.pv_kw),
        cfg.aux_standby_kw,
        peak_imp_kw,
        1.0,
    )
    elec_tol = max(1e-12, 1e-9 * elec_scale)

    tes_scale = max(
        cap,
        tes_charge_kwh + tes_discharge_kwh + tes_standby_kwh,
        1.0,
    )
    tes_tol = max(1e-12, 1e-9 * tes_scale)

    e_init = tes_energy_s[0]
    e_end = tes_energy_s[-1]
    tes_net_sum = math.fsum(tes_step_deltas)
    tes_balance_err = abs((e_end - e_init) - tes_net_sum)

    unmet_hours = math.fsum(dt for u in unmet_s if u > cool_tol)

    all_balanced = (
        max_cool_err <= cool_tol
        and max_elec_err <= elec_tol
        and tes_balance_err <= tes_tol
    )

    return {
        "series": {
            "chiller_direct_th_kw": chiller_direct_s,
            "free_cooling_th_kw": free_cooling_s,
            "tes_charge_th_kw": tes_charge_s,
            "tes_discharge_th_kw": tes_discharge_s,
            "unmet_cooling_th_kw": unmet_s,
            "tes_energy_kwh_th": tes_energy_s,
            "tes_soc": tes_soc_s,
            "tes_standby_loss_kwh_th": tes_standby_s,
            "chiller_cop_cw": list(pre.cop_cw),
            "chiller_cop_charge": list(pre.cop_charge),
            "chiller_plr": chiller_plr_s,
            "chiller_elec_kw": chiller_elec_s,
            "free_cooling_elec_kw": fc_elec_s,
            "aux_elec_kw": aux_elec_s,
            "grid_import_kw": grid_imp_s,
            "grid_export_kw": grid_exp_s,
            "pv_curtailed_kw": pv_curt_s,
            "step_energy_cost_eur": step_cost_s,
        },
        "kpis": {
            "total_cooling_demand_kwh_th": total_demand_kwh,
            "total_cooling_served_kwh_th": total_served_kwh,
            "chiller_direct_kwh_th": chiller_direct_kwh,
            "free_cooling_kwh_th": free_cooling_kwh,
            "tes_charge_kwh_th": tes_charge_kwh,
            "tes_discharge_kwh_th": tes_discharge_kwh,
            "tes_standby_loss_kwh_th": tes_standby_kwh,
            "unmet_cooling_kwh_th": unmet_kwh,
            "unmet_cooling_hours": unmet_hours,
            "chiller_elec_kwh": chiller_elec_kwh,
            "free_cooling_elec_kwh": fc_elec_kwh,
            "aux_elec_kwh": aux_elec_kwh,
            "total_plant_elec_kwh": total_plant_elec_kwh,
            "grid_import_kwh": grid_imp_kwh,
            "grid_export_kwh": grid_exp_kwh,
            "pv_curtailed_kwh": pv_curt_kwh,
            "peak_grid_import_kw": peak_imp_kw,
            "energy_cost_eur": energy_cost_eur,
            "demand_charge_cost_eur": demand_charge_cost_eur,
            "total_cost_eur": total_cost_eur,
            "co2_emissions_kg": co2_kg,
            "seasonal_plant_cop": seasonal_cop,
            "rated_eseer": rated_eseer,
            "e_init_kwh_th": e_init,
            "e_end_kwh_th": e_end,
        },
        "conservation": {
            "max_cooling_balance_error_kw": max_cool_err,
            "max_electrical_balance_error_kw": max_elec_err,
            "tes_energy_balance_error_kwh_th": tes_balance_err,
            "cooling_tolerance_kw": cool_tol,
            "electrical_tolerance_kw": elec_tol,
            "tes_tolerance_kwh_th": tes_tol,
            "all_balanced": all_balanced,
        },
    }


# ---------------------------------------------------------------------------
# Flexible TES dispatch optimizer (O(N) bounded-block causal arbitrage + peak cap)
# ---------------------------------------------------------------------------
def _exact_step_cost(
    t: int,
    q_direct: float,
    q_charge: float,
    inp: _SimulationInputs,
    pre: _PrecomputedStepData,
) -> float:
    _, _, _, _, _, cost = _step_electrical_and_cost(
        q_direct,
        q_charge,
        pre.free_cooling_elec_kw[t],
        pre.cop_cw[t],
        pre.cop_charge[t],
        inp.pv_kw[t],
        inp.import_price_eur_per_kwh[t],
        inp.export_price_eur_per_kwh[t],
        inp.step_hours,
        inp.allow_pv_curtailment,
        inp.chiller,
    )
    return cost


def _plan_block_dispatch(
    inp: _SimulationInputs,
    pre: _PrecomputedStepData,
    start: int,
    end: int,
    e_start: float,
    p_cap_kw: float | None,
) -> tuple[list[float], list[float]]:
    """Plan TES charge/discharge (kW_th) on block [start, end) with causal physics."""
    b_len = end - start
    dt = inp.step_hours
    cfg = inp.chiller
    tes = inp.tes
    e_min = tes.e_min_kwh_th
    e_max = tes.e_max_kwh_th
    eta_c = tes.eta_charge
    eta_d = tes.eta_discharge
    eta_rt = eta_c * eta_d
    ret = inp.retention

    chg = [0.0] * b_len
    dis = [0.0] * b_len

    if tes.capacity_kwh_th <= 0.0 or (e_max - e_min) <= 1e-12:
        return chg, dis

    if inp.loss_fraction > 0.0:
        log_ret = dt * math.log1p(-tes.standby_gain_per_hour)
        max_lookback = min(b_len, max(1, int(math.ceil(math.log(1e-6) / log_ret))))
    else:
        max_lookback = b_len

    r_pow = [1.0] * (max_lookback + 1)
    r_inv = [1.0] * (max_lookback + 1)
    inv_ret = 1.0 / ret
    for k in range(1, max_lookback + 1):
        r_pow[k] = r_pow[k - 1] * ret
        r_inv[k] = r_inv[k - 1] * inv_ret

    # Energy trajectory e_soc[0..b_len], initialized to passive decay of e_start
    e_soc = [e_min] * (b_len + 1)
    e_soc[0] = e_start
    remaining_init_e = max(0.0, e_start - e_min)
    if remaining_init_e > 1e-12:
        for i in range(b_len):
            e_soc[i + 1] = e_min + (e_soc[i] - e_min) * ret

    max_chg_total = [0.0] * b_len
    pv_chg_cap = [0.0] * b_len
    req_dis = [0.0] * b_len
    has_req_dis = False

    use_global_disc = b_len <= max_lookback
    # Offers: [discounted_cost, local_idx, tier] where tier 0=PV, 1=grid
    charge_offers: list[tuple[float, int, int]] = []

    q_max = cfg.q_max_kw_th
    res_all = pre.residual_demand_kw
    base_direct = pre.base_chiller_direct_kw
    base_imp = pre.base_grid_import_kw
    unc_chg_hi = pre.unconstrained_chg_hi
    unc_pv_cap = pre.unconstrained_pv_chg_cap
    unc_pv_cost = pre.unconstrained_pv_unit_cost
    unc_grid_cost = pre.unconstrained_grid_unit_cost
    unc_max_imp = pre.unconstrained_max_chg_imp_kw
    dis_val_all = pre.dis_unit_val
    fc_elec_all = pre.free_cooling_elec_kw
    cop_cw_all = pre.cop_cw
    cop_chg_all = pre.cop_charge
    pv_all = inp.pv_kw
    imp_price_all = inp.import_price_eur_per_kwh

    for i in range(b_len):
        t = start + i
        res_t = res_all[t]
        q_dir_base = base_direct[t]

        if p_cap_kw is not None and base_imp[t] > p_cap_kw + 1e-12:
            q_dir_lim = _solve_max_q_direct_for_elec_limit(
                q_dir_base,
                p_cap_kw + pv_all[t],
                fc_elec_all[t],
                cop_cw_all[t],
                cop_chg_all[t],
                cfg,
            )
            if q_dir_lim < q_dir_base - 1e-12:
                r_d = min(max(0.0, res_t - q_dir_lim), tes.max_discharge_kw_th)
                q_dir_after = min(max(0.0, res_t - r_d), q_max)
                if r_d > 1e-12 and q_dir_after < q_dir_base - 1e-12:
                    req_dis[i] = r_d
                    has_req_dis = True

        chg_hi = unc_chg_hi[t]
        if p_cap_kw is not None and chg_hi > 0.0 and unc_max_imp[t] > p_cap_kw + 1e-12:
            chg_hi = _solve_max_q_charge_for_elec_limit(
                q_dir_base,
                chg_hi,
                p_cap_kw + pv_all[t],
                fc_elec_all[t],
                cop_cw_all[t],
                cop_chg_all[t],
                cfg,
            )
        max_chg_total[i] = chg_hi
        if chg_hi > 0.0:
            q_pv = min(unc_pv_cap[t], chg_hi)
            pv_chg_cap[i] = q_pv
            if use_global_disc:
                ri_eta = r_pow[i] / eta_c
                if q_pv > 1e-12:
                    charge_offers.append((unc_pv_cost[t] * ri_eta, i, 0))
                if chg_hi - q_pv > 1e-12:
                    charge_offers.append((unc_grid_cost[t] * ri_eta, i, 1))

    if use_global_disc:
        charge_offers.sort(key=lambda item: item[0])

    def _max_tank_draw_energy(idx: int) -> float:
        e_after = e_min + (e_soc[idx] - e_min) * ret
        avail = e_after - e_min
        if avail <= 1e-12:
            return 0.0
        limit = avail
        decay = 1.0
        for s in range(idx + 1, b_len + 1):
            surplus = e_soc[s] - e_min
            if surplus <= 1e-12:
                return 0.0
            bound = surplus / decay
            if bound < limit:
                limit = bound
            decay *= ret
            if decay < 1e-9:
                break
        return max(0.0, limit)

    def _apply_tank_draw(idx: int, d_e_removed: float) -> None:
        nonlocal remaining_init_e
        # Account for the equivalent time-0 initial energy consumed
        if idx < max_lookback:
            remaining_init_e = max(0.0, remaining_init_e - d_e_removed * r_inv[idx + 1])
        else:
            remaining_init_e = 0.0
        decay = 1.0
        for s in range(idx + 1, b_len + 1):
            val = e_soc[s] - d_e_removed * decay
            e_soc[s] = val if val > e_min else e_min
            decay *= ret
            if decay < 1e-15:
                break

    def _try_pair_transfer(
        ic: int,
        idis: int,
        tier: int,
        need_dis_kw: float,
        *,
        require_cost_reduction: bool,
    ) -> float:
        rem_chg_kw = (
            pv_chg_cap[ic] - chg[ic] if tier == 0 else max_chg_total[ic] - chg[ic]
        )
        if rem_chg_kw <= 1e-12:
            return 0.0

        # Fast-reject full tank at either endpoint before scanning interior
        limit = e_max - e_soc[ic + 1]
        if limit <= 1e-12:
            return 0.0
        span = idis - ic
        if e_max - e_soc[idis] <= 1e-12:
            return 0.0

        surv = r_pow[span]
        for s in range(ic + 2, idis + 1):
            headroom = e_max - e_soc[s]
            if headroom <= 1e-12:
                return 0.0
            bound = headroom * r_inv[s - ic - 1]
            if bound < limit:
                limit = bound

        max_dis_from_chg = rem_chg_kw * eta_rt * surv
        max_dis_from_tank = limit * surv * eta_d / dt
        d_dis = need_dis_kw if need_dis_kw < max_dis_from_chg else max_dis_from_chg
        if max_dis_from_tank < d_dis:
            d_dis = max_dis_from_tank
        if d_dis <= 1e-12:
            return 0.0

        tc = start + ic
        td = start + idis
        q_dir_c = base_direct[tc]
        res_d = res_all[td]
        dis_before = dis[idis]
        q_dir_d = min(max(0.0, res_d - dis_before), q_max)

        if require_cost_reduction:
            base_c_cost = _exact_step_cost(tc, q_dir_c, chg[ic], inp, pre)
            base_d_cost = _exact_step_cost(td, q_dir_d, 0.0, inp, pre)
            base_sum = base_c_cost + base_d_cost - 1e-12
            cand_dis = d_dis
            cand_chg = cand_dis / (eta_rt * surv)
            q_dir_d_after = min(max(0.0, res_d - (dis_before + cand_dis)), q_max)
            if (
                _exact_step_cost(tc, q_dir_c, chg[ic] + cand_chg, inp, pre)
                + _exact_step_cost(td, q_dir_d_after, 0.0, inp, pre)
                >= base_sum
            ):
                cand_dis = 0.5 * d_dis
                cand_chg = cand_dis / (eta_rt * surv)
                q_dir_d_after = min(max(0.0, res_d - (dis_before + cand_dis)), q_max)
                if (
                    _exact_step_cost(tc, q_dir_c, chg[ic] + cand_chg, inp, pre)
                    + _exact_step_cost(td, q_dir_d_after, 0.0, inp, pre)
                    >= base_sum
                ):
                    return 0.0
            d_dis = cand_dis

        d_chg = d_dis / (eta_rt * surv)
        d_e_stored = d_chg * eta_c * dt
        chg[ic] += d_chg
        dis[idis] += d_dis
        for s in range(ic + 1, idis + 1):
            val = e_soc[s] + d_e_stored * r_pow[s - ic - 1]
            e_soc[s] = val if val < e_max else e_max
        return d_dis

    def _local_offers_for(idis: int) -> list[tuple[float, int, int]]:
        lo = max(0, idis - max_lookback)
        local: list[tuple[float, int, int]] = []
        for ic in range(lo, idis):
            if dis[ic] > 0.0 or e_max - e_soc[ic + 1] <= 1e-12:
                continue
            tc = start + ic
            rem_pv = pv_chg_cap[ic] - chg[ic]
            inv_denom = r_inv[idis - ic] / eta_rt
            if rem_pv > 1e-12:
                local.append((unc_pv_cost[tc] * inv_denom, ic, 0))
            rem_tot = max_chg_total[ic] - chg[ic]
            if rem_tot - max(0.0, rem_pv) > 1e-12:
                local.append((unc_grid_cost[tc] * inv_denom, ic, 1))
        local.sort(key=lambda item: item[0])
        return local

    # -----------------------------------------------------------------------
    # Pass 2: Mandatory peak-shaving discharges (when p_cap_kw is active)
    # -----------------------------------------------------------------------
    if has_req_dis:
        for idis in range(b_len):
            need = req_dis[idis] - dis[idis]
            if need <= 1e-12:
                continue
            if remaining_init_e > 1e-12:
                avail_tank_e = _max_tank_draw_energy(idis)
                if avail_tank_e > 1e-12:
                    d_tank = min(need, avail_tank_e * eta_d / dt)
                    dis[idis] += d_tank
                    _apply_tank_draw(idis, d_tank * dt / eta_d)
                    need -= d_tank
            if need <= 1e-12:
                continue

            barrier = 0
            for s in range(idis, 0, -1):
                if e_max - e_soc[s] <= 1e-12:
                    barrier = s
                    break
            if barrier >= idis:
                continue

            offers = charge_offers if use_global_disc else _local_offers_for(idis)
            for _, ic, tier in offers:
                if need <= 1e-12 or barrier >= idis:
                    break
                if ic < barrier or ic >= idis or dis[ic] > 0.0:
                    continue
                if (tier == 0 and pv_chg_cap[ic] - chg[ic] <= 1e-12) or (
                    tier == 1 and max_chg_total[ic] - chg[ic] <= 1e-12
                ):
                    continue
                moved = _try_pair_transfer(
                    ic, idis, tier, need, require_cost_reduction=False
                )
                if moved > 0.0:
                    need -= moved
                    for s in range(idis, ic, -1):
                        if e_max - e_soc[s] <= 1e-12:
                            if s > barrier:
                                barrier = s
                            break

    # -----------------------------------------------------------------------
    # Pass 3: Profitable energy arbitrage (highest discharge value first)
    # -----------------------------------------------------------------------
    dis_candidates: list[tuple[float, int]] = []
    for i in range(b_len):
        t = start + i
        res_t = res_all[t]
        cap_dis = min(res_t, tes.max_discharge_kw_th) - dis[i]
        if cap_dis > 1e-12 and chg[i] <= 1e-12:
            if dis[i] > 1e-12 and res_t > q_max:
                q_now = min(max(0.0, res_t - dis[i]), q_max)
                q_end = min(max(0.0, res_t - (dis[i] + cap_dis)), q_max)
                est_val_i = (
                    _exact_step_cost(t, q_now, 0.0, inp, pre)
                    - _exact_step_cost(t, q_end, 0.0, inp, pre)
                ) / (cap_dis * dt)
            else:
                est_val_i = dis_val_all[t]
            dis_candidates.append((est_val_i, i))
    dis_candidates.sort(key=lambda item: item[0], reverse=True)

    # Active-offer list compacted lazily when offers become exhausted
    active_offers = charge_offers if use_global_disc else []

    for est_val, idis in dis_candidates:
        if chg[idis] > 1e-12:
            continue
        td = start + idis
        res_d = res_all[td]
        rem_dis = min(res_d, tes.max_discharge_kw_th) - dis[idis]
        if rem_dis <= 1e-12:
            continue

        barrier = 0
        for s in range(idis, 0, -1):
            if e_max - e_soc[s] <= 1e-12:
                barrier = s
                break

        offers = active_offers if use_global_disc else _local_offers_for(idis)
        used_tank = remaining_init_e <= 1e-12
        inv_eta_d_r = r_inv[idis] / eta_d if use_global_disc else 1.0
        cutoff = est_val * 1.15 + 1e-6
        dead_count = 0

        for disc_key, ic, tier in offers:
            if rem_dis <= 1e-12:
                break
            if dis[ic] > 0.0 or e_max - e_soc[ic + 1] <= 1e-12:
                dead_count += 1
                continue
            rem_tier = (
                pv_chg_cap[ic] - chg[ic] if tier == 0 else max_chg_total[ic] - chg[ic]
            )
            if rem_tier <= 1e-12:
                dead_count += 1
                continue
            if ic < barrier or ic >= idis:
                continue

            deliv_est = disc_key * inv_eta_d_r if use_global_disc else disc_key

            if not used_tank and deliv_est >= 0.0:
                used_tank = True
                avail_tank_e = _max_tank_draw_energy(idis)
                if avail_tank_e > 1e-12:
                    d_tank = min(rem_dis, avail_tank_e * eta_d / dt)
                    q_dir_now = min(max(0.0, res_d - dis[idis]), q_max)
                    q_dir_after = min(max(0.0, res_d - (dis[idis] + d_tank)), q_max)
                    c_before = _exact_step_cost(td, q_dir_now, 0.0, inp, pre)
                    c_after = _exact_step_cost(td, q_dir_after, 0.0, inp, pre)
                    if c_after < c_before - 1e-12:
                        dis[idis] += d_tank
                        _apply_tank_draw(idis, d_tank * dt / eta_d)
                        rem_dis -= d_tank
                        if rem_dis <= 1e-12:
                            break

            if deliv_est > cutoff and deliv_est >= 0.0:
                break

            moved = _try_pair_transfer(
                ic, idis, tier, rem_dis, require_cost_reduction=True
            )
            if moved > 0.0:
                rem_dis -= moved
                if res_d > q_max and remaining_init_e > 1e-12:
                    used_tank = False
                for s in range(idis, ic, -1):
                    if e_max - e_soc[s] <= 1e-12:
                        if s > barrier:
                            barrier = s
                        break
                if barrier >= idis:
                    break

        if use_global_disc and dead_count > 12:
            active_offers = [
                item
                for item in active_offers
                if dis[item[1]] <= 0.0
                and e_max - e_soc[item[1] + 1] > 1e-12
                and (
                    (item[2] == 0 and pv_chg_cap[item[1]] - chg[item[1]] > 1e-12)
                    or (item[2] == 1 and max_chg_total[item[1]] - chg[item[1]] > 1e-12)
                )
            ]

        if not used_tank and rem_dis > 1e-12 and remaining_init_e > 1e-12:
            avail_tank_e = _max_tank_draw_energy(idis)
            if avail_tank_e > 1e-12:
                d_tank = min(rem_dis, avail_tank_e * eta_d / dt)
                q_dir_now = min(max(0.0, res_d - dis[idis]), q_max)
                q_dir_after = min(max(0.0, res_d - (dis[idis] + d_tank)), q_max)
                c_before = _exact_step_cost(td, q_dir_now, 0.0, inp, pre)
                c_after = _exact_step_cost(td, q_dir_after, 0.0, inp, pre)
                if c_after < c_before - 1e-12:
                    dis[idis] += d_tank
                    _apply_tank_draw(idis, d_tank * dt / eta_d)

    # -----------------------------------------------------------------------
    # Pass 4: Negative EPEX price absorption into any remaining tank headroom
    # -----------------------------------------------------------------------
    for ic in range(b_len):
        tc = start + ic
        if imp_price_all[tc] >= 0.0 or dis[ic] > 1e-12:
            continue
        rem_chg = max_chg_total[ic] - chg[ic]
        if rem_chg <= 1e-12:
            continue
        limit = e_max - e_soc[ic + 1]
        if limit <= 1e-12:
            continue
        decay = 1.0
        for s in range(ic + 1, b_len + 1):
            headroom = e_max - e_soc[s]
            if headroom <= 1e-12:
                limit = 0.0
                break
            bound = headroom / decay
            if bound < limit:
                limit = bound
            decay *= ret
            if decay < 1e-9:
                break
        if limit <= 1e-12:
            continue

        d_chg = min(rem_chg, limit / (eta_c * dt))
        if d_chg <= 1e-12:
            continue
        q_dir_c = base_direct[tc]
        c_before = _exact_step_cost(tc, q_dir_c, chg[ic], inp, pre)
        c_after = _exact_step_cost(tc, q_dir_c, chg[ic] + d_chg, inp, pre)
        if c_after < c_before - 1e-12:
            chg[ic] += d_chg
            d_e = d_chg * eta_c * dt
            decay = 1.0
            for s in range(ic + 1, b_len + 1):
                val = e_soc[s] + d_e * decay
                e_soc[s] = val if val < e_max else e_max
                decay *= ret
                if decay < 1e-15:
                    break

    return chg, dis


def _plan_window_with_rolling_blocks(
    inp: _SimulationInputs,
    pre: _PrecomputedStepData,
    w_start: int,
    w_end: int,
    e_start: float,
    p_cap_kw: float | None,
    *,
    unconstrained_chg: Sequence[float] | None = None,
    unconstrained_dis: Sequence[float] | None = None,
    unconstrained_imp: Sequence[float] | None = None,
    unconstrained_e: Sequence[float] | None = None,
) -> tuple[list[float], list[float], float]:
    """Plan TES dispatch across [w_start, w_end) in O(N) bounded blocks with lookahead."""
    w_len = w_end - w_start
    dt = inp.step_hours
    tes = inp.tes
    e_min = tes.e_min_kwh_th
    e_max = tes.e_max_kwh_th
    eta_c = tes.eta_charge
    eta_d = tes.eta_discharge
    loss_frac = inp.loss_fraction

    # Bounded block lengths keep 35,040-step execution cleanly O(N)
    if dt >= 0.5:
        commit_steps = max(48, int(round(48.0 / dt)))
        overlap_steps = max(12, int(round(12.0 / dt)))
    else:
        commit_steps = max(48, int(round(24.0 / dt)))
        overlap_steps = max(16, int(round(8.0 / dt)))

    if w_len <= max(168, commit_steps + overlap_steps):
        chg, dis = _plan_block_dispatch(inp, pre, w_start, w_end, e_start, p_cap_kw)
        e_curr = e_start
        for i in range(w_len):
            standby = max(0.0, e_curr - e_min) * loss_frac
            e_curr = min(
                e_max,
                max(e_min, e_curr - standby + (chg[i] * eta_c - dis[i] / eta_d) * dt),
            )
        return chg, dis, e_curr

    full_chg: list[float] = [0.0] * w_len
    full_dis: list[float] = [0.0] * w_len
    e_curr = e_start
    pos = w_start
    e_match_tol = max(1e-6, 1e-6 * max(tes.capacity_kwh_th, 1.0))
    while pos < w_end:
        block_commit_end = min(w_end, pos + commit_steps)
        block_plan_end = min(w_end, block_commit_end + overlap_steps)
        n_commit = block_commit_end - pos
        offset = pos - w_start

        # Fast path: reuse unconstrained block if starting SoC matches and peak <= p_cap_kw
        reused = False
        if (
            p_cap_kw is not None
            and unconstrained_chg is not None
            and unconstrained_dis is not None
            and unconstrained_imp is not None
            and unconstrained_e is not None
            and abs(e_curr - unconstrained_e[offset]) <= e_match_tol
        ):
            block_peak = max(unconstrained_imp[offset : offset + n_commit])
            if block_peak <= p_cap_kw + 1e-9:
                reused = True
                for i in range(n_commit):
                    full_chg[offset + i] = unconstrained_chg[offset + i]
                    full_dis[offset + i] = unconstrained_dis[offset + i]
                e_curr = unconstrained_e[offset + n_commit]

        if not reused:
            b_chg, b_dis = _plan_block_dispatch(
                inp, pre, pos, block_plan_end, e_curr, p_cap_kw
            )
            for i in range(n_commit):
                c_val = b_chg[i]
                d_val = b_dis[i]
                full_chg[offset + i] = c_val
                full_dis[offset + i] = d_val
                standby = max(0.0, e_curr - e_min) * loss_frac
                e_curr = min(
                    e_max,
                    max(
                        e_min,
                        e_curr - standby + (c_val * eta_c - d_val / eta_d) * dt,
                    ),
                )
        pos = block_commit_end
    return full_chg, full_dis, e_curr


def _evaluate_window_cost(
    inp: _SimulationInputs,
    pre: _PrecomputedStepData,
    w_start: int,
    w_end: int,
    e_start: float,
    chg: Sequence[float],
    dis: Sequence[float],
) -> tuple[float, float, list[float], list[float]]:
    """Return exact (total_cost_eur, e_end_kwh_th, grid_imp_kw, e_series) for window."""
    dt = inp.step_hours
    cfg = inp.chiller
    tes = inp.tes
    e_min = tes.e_min_kwh_th
    e_max = tes.e_max_kwh_th
    eta_c = tes.eta_charge
    eta_d = tes.eta_discharge
    loss_frac = inp.loss_fraction

    w_len = w_end - w_start
    e_curr = e_start
    step_costs: list[float] = [0.0] * w_len
    imp_series: list[float] = [0.0] * w_len
    e_series: list[float] = [0.0] * (w_len + 1)
    e_series[0] = e_curr
    peak_imp = 0.0

    res_all = pre.residual_demand_kw
    fc_e_all = pre.free_cooling_elec_kw
    cop_cw_all = pre.cop_cw
    cop_chg_all = pre.cop_charge
    pv_all = inp.pv_kw
    imp_p_all = inp.import_price_eur_per_kwh
    exp_p_all = inp.export_price_eur_per_kwh
    base_imp_all = pre.base_grid_import_kw
    base_cost_all = pre.base_step_cost_eur

    for i in range(w_len):
        t = w_start + i
        standby = max(0.0, e_curr - e_min) * loss_frac
        e_after = e_curr - standby
        p_d = dis[i]
        p_c = chg[i]
        if p_d <= 0.0 and p_c <= 0.0:
            e_curr = e_after
            imp = base_imp_all[t]
            e_cost = base_cost_all[t]
        else:
            res = res_all[t]
            d_val = (
                min(
                    p_d,
                    res,
                    tes.max_discharge_kw_th,
                    max(0.0, (e_after - e_min) * eta_d / dt),
                )
                if p_d > 0.0
                else 0.0
            )
            q_dir = min(res - d_val, cfg.q_max_kw_th)
            if d_val > 0.0 or p_c <= 0.0:
                c_val = 0.0
            else:
                c_val = min(
                    p_c,
                    max(0.0, cfg.q_max_kw_th - q_dir),
                    tes.max_charge_kw_th,
                    max(0.0, (e_max - e_after) / (eta_c * dt)),
                )
            e_curr = min(
                e_max,
                max(e_min, e_after + (c_val * eta_c - d_val / eta_d) * dt),
            )
            _, _, imp, _, _, e_cost = _step_electrical_and_cost(
                q_dir,
                c_val,
                fc_e_all[t],
                cop_cw_all[t],
                cop_chg_all[t],
                pv_all[t],
                imp_p_all[t],
                exp_p_all[t],
                dt,
                inp.allow_pv_curtailment,
                cfg,
            )
        e_series[i + 1] = e_curr
        step_costs[i] = e_cost
        imp_series[i] = imp
        if imp > peak_imp:
            peak_imp = imp
    total_cost = math.fsum(step_costs) + peak_imp * inp.demand_charge_eur_per_kw
    return total_cost, e_curr, imp_series, e_series


def _optimize_flexible_schedule(
    inp: _SimulationInputs,
    pre: _PrecomputedStepData,
) -> tuple[list[float], list[float]]:
    """Compute cost-optimal flexible TES charge/discharge schedule across all windows."""
    n = inp.n_steps
    tes = inp.tes
    if tes.capacity_kwh_th <= 0.0 or (tes.e_max_kwh_th - tes.e_min_kwh_th) <= 1e-12:
        return [0.0] * n, [0.0] * n

    full_chg = [0.0] * n
    full_dis = [0.0] * n
    windows = _billing_windows(n, inp.demand_charge_period_steps)
    e_curr = tes.e_init_kwh_th

    for w_start, w_end in windows:
        w_len = w_end - w_start
        zero_vec = [0.0] * w_len
        base_cost, base_e_end, _, _ = _evaluate_window_cost(
            inp, pre, w_start, w_end, e_curr, zero_vec, zero_vec
        )
        best_cost = base_cost
        best_chg = zero_vec
        best_dis = zero_vec
        best_e_end = base_e_end

        # Always evaluate unconstrained arbitrage (p_cap = None) first
        unc_chg, unc_dis, _ = _plan_window_with_rolling_blocks(
            inp, pre, w_start, w_end, e_curr, None
        )
        unc_cost, unc_e_end, unc_imp, unc_e = _evaluate_window_cost(
            inp, pre, w_start, w_end, e_curr, unc_chg, unc_dis
        )
        if unc_cost < best_cost - 1e-12:
            best_cost = unc_cost
            best_chg = unc_chg
            best_dis = unc_dis
            best_e_end = unc_e_end

        if inp.demand_charge_eur_per_kw > 0.0:
            peak_base = max(pre.base_grid_import_kw[w_start:w_end])
            if peak_base > 1e-9:
                # Hard lower bound on peak import under max TES discharge
                p_hard_min = 0.0
                for t in range(w_start, w_end):
                    if pre.base_grid_import_kw[t] <= p_hard_min:
                        continue
                    q_min_dir = max(
                        0.0,
                        min(
                            pre.residual_demand_kw[t] - tes.max_discharge_kw_th,
                            inp.chiller.q_max_kw_th,
                        ),
                    )
                    _, _, imp_min, _, _, _ = _step_electrical_and_cost(
                        q_min_dir,
                        0.0,
                        pre.free_cooling_elec_kw[t],
                        pre.cop_cw[t],
                        pre.cop_charge[t],
                        inp.pv_kw[t],
                        inp.import_price_eur_per_kwh[t],
                        inp.export_price_eur_per_kwh[t],
                        inp.step_hours,
                        inp.allow_pv_curtailment,
                        inp.chiller,
                    )
                    if imp_min > p_hard_min:
                        p_hard_min = imp_min

                candidate_caps: list[float] = []
                if max(unc_imp) > peak_base + 1e-6:
                    candidate_caps.append(peak_base)
                if peak_base > p_hard_min + 1e-6:
                    span = peak_base - p_hard_min
                    for frac in (0.65, 0.30, 0.0):
                        candidate_caps.append(p_hard_min + frac * span)

                best_cap: float | None = None
                evaluated: list[float] = []
                for p_cap in candidate_caps:
                    c_chg, c_dis, _ = _plan_window_with_rolling_blocks(
                        inp,
                        pre,
                        w_start,
                        w_end,
                        e_curr,
                        p_cap,
                        unconstrained_chg=unc_chg,
                        unconstrained_dis=unc_dis,
                        unconstrained_imp=unc_imp,
                        unconstrained_e=unc_e,
                    )
                    c_cost, c_e_end, _, _ = _evaluate_window_cost(
                        inp, pre, w_start, w_end, e_curr, c_chg, c_dis
                    )
                    evaluated.append(p_cap)
                    if c_cost < best_cost - 1e-12:
                        best_cost = c_cost
                        best_chg = c_chg
                        best_dis = c_dis
                        best_e_end = c_e_end
                        best_cap = p_cap
                    elif best_cap is not None and p_cap < best_cap:
                        # Tighter cap became more expensive (infeasible/excess loss); stop descending
                        break

                # One-step midpoint refinement around the best finite peak cap
                if best_cap is not None:
                    sorted_caps = sorted(evaluated)
                    idx = sorted_caps.index(best_cap)
                    lo_cap = sorted_caps[idx - 1] if idx > 0 else best_cap
                    hi_cap = (
                        sorted_caps[idx + 1]
                        if idx + 1 < len(sorted_caps)
                        else peak_base
                    )
                    for p_cap in (0.5 * (lo_cap + best_cap), 0.5 * (best_cap + hi_cap)):
                        if abs(p_cap - best_cap) <= 1e-9:
                            continue
                        c_chg, c_dis, _ = _plan_window_with_rolling_blocks(
                            inp,
                            pre,
                            w_start,
                            w_end,
                            e_curr,
                            p_cap,
                            unconstrained_chg=unc_chg,
                            unconstrained_dis=unc_dis,
                            unconstrained_imp=unc_imp,
                            unconstrained_e=unc_e,
                        )
                        c_cost, c_e_end, _, _ = _evaluate_window_cost(
                            inp, pre, w_start, w_end, e_curr, c_chg, c_dis
                        )
                        if c_cost < best_cost - 1e-12:
                            best_cost = c_cost
                            best_chg = c_chg
                            best_dis = c_dis
                            best_e_end = c_e_end

        for i in range(w_len):
            full_chg[w_start + i] = best_chg[i]
            full_dis[w_start + i] = best_dis[i]
        e_curr = best_e_end

    return full_chg, full_dis


# ---------------------------------------------------------------------------
# Main pure calculation entry point
# ---------------------------------------------------------------------------
def calculate_chiller_cooling_tes(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate commercial chiller plant with chilled-water or ice TES flexibility.

    Compares a direct-cooling baseline (free-cooling economizer + electric chiller,
    zero active TES charge/discharge) against cost-optimal flexible TES dispatch
    and returns full per-step time series, conservation diagnostics, and
    baseline-delta KPIs.

    Args:
        payload: Dictionary of validated inputs including required time series
            (``cooling_demand_kw_th``, ``ambient_temp_c``,
            ``import_price_eur_per_kwh``), optional time series (``pv_kw``,
            ``export_price_eur_per_kwh``, ``emission_factor_kg_per_kwh``),
            tariff settings (``step_hours``, ``demand_charge_eur_per_kw``,
            ``demand_charge_period_steps``, ``allow_pv_curtailment``), and
            chiller/TES parameters (nested under ``"chiller"`` / ``"tes"`` or
            flat at top level).

    Returns:
        Dictionary containing ``"config"``, ``"baseline"``, ``"flexible"``, and
        ``"delta"`` results with exact conservation checks.
    """
    inp = _parse_inputs(payload)
    pre = _precompute_step_data(inp)

    rated_eseer = _compute_weighted_seasonal_rating(inp.chiller, _ESEER_POINTS)
    rated_iplv = _compute_weighted_seasonal_rating(inp.chiller, _IPLV_POINTS)

    zeros = [0.0] * inp.n_steps
    baseline = _simulate_schedule(inp, pre, zeros, zeros, rated_eseer=rated_eseer)

    flex_chg, flex_dis = _optimize_flexible_schedule(inp, pre)
    flexible = _simulate_schedule(inp, pre, flex_chg, flex_dis, rated_eseer=rated_eseer)

    # Hard dominance guard: flexible total cost must never exceed baseline total cost
    base_total_cost = float(baseline["kpis"]["total_cost_eur"])
    flex_total_cost = float(flexible["kpis"]["total_cost_eur"])
    if flex_total_cost > base_total_cost:
        flexible = _simulate_schedule(inp, pre, zeros, zeros, rated_eseer=rated_eseer)
        flex_total_cost = float(flexible["kpis"]["total_cost_eur"])

    base_kpis: dict[str, float] = baseline["kpis"]
    flex_kpis: dict[str, float] = flexible["kpis"]

    cost_savings = base_total_cost - flex_total_cost
    cost_savings_pct = (
        (cost_savings / abs(base_total_cost)) * 100.0
        if abs(base_total_cost) > 1e-12
        else 0.0
    )
    peak_base = base_kpis["peak_grid_import_kw"]
    peak_flex = flex_kpis["peak_grid_import_kw"]
    peak_reduction = peak_base - peak_flex
    peak_reduction_pct = (
        (peak_reduction / peak_base) * 100.0 if peak_base > 1e-12 else 0.0
    )

    return {
        "config": {
            "steps": inp.n_steps,
            "step_hours": inp.step_hours,
            "storage_type": inp.tes.storage_type,
            "effective_charge_cop_factor": inp.tes.charge_mode_factor,
            "rated_eseer": rated_eseer,
            "rated_iplv": rated_iplv,
        },
        "baseline": baseline,
        "flexible": flexible,
        "delta": {
            "cost_savings_eur": cost_savings,
            "cost_savings_pct": cost_savings_pct,
            "energy_cost_savings_eur": (
                base_kpis["energy_cost_eur"] - flex_kpis["energy_cost_eur"]
            ),
            "demand_charge_savings_eur": (
                base_kpis["demand_charge_cost_eur"]
                - flex_kpis["demand_charge_cost_eur"]
            ),
            "peak_grid_import_reduction_kw": peak_reduction,
            "peak_grid_import_reduction_pct": peak_reduction_pct,
            "cooling_shifted_kwh_th": flex_kpis["tes_discharge_kwh_th"],
            "co2_reduction_kg": (
                base_kpis["co2_emissions_kg"] - flex_kpis["co2_emissions_kg"]
            ),
            "unmet_cooling_reduction_kwh_th": (
                base_kpis["unmet_cooling_kwh_th"] - flex_kpis["unmet_cooling_kwh_th"]
            ),
            "unmet_cooling_hours_reduction": (
                base_kpis["unmet_cooling_hours"] - flex_kpis["unmet_cooling_hours"]
            ),
            "seasonal_plant_cop_delta": (
                flex_kpis["seasonal_plant_cop"] - base_kpis["seasonal_plant_cop"]
            ),
        },
    }
