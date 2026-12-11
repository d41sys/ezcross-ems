"""ISO/IEC/IEEE 80005 shore-power cold ironing & EU FuelEU Maritime port microgrid engine.

Pure calculation module (zero DB, network, or file I/O; deterministic dict-in / dict-out).

Models:
1. Multi-berth High-Voltage Shore Connection (HVSC 6.6 kV / 11 kV, ISO/IEC/IEEE 80005-1)
   and Low-Voltage Shore Connection (LVSC, ISO/IEC/IEEE 80005-3) electrical conversion
   chains, including 50 Hz / 60 Hz static frequency converter (SFC) engagement vs bypass,
   isolation transformer losses, standby losses, and connect/disconnect transition windows.
2. Terminal microgrid dispatch with substation feeder capacity limit, local PV generation,
   and shore-side BESS peak shaving / feeder headroom support with strict SoC bounds and
   exact per-step power balance and energy conservation across 8,760h and 35,040-step
   (15-min) horizons via ``math.fsum`` and Neumaier compensated accumulation.
3. EU FuelEU Maritime Regulation (EU) 2023/1805 at-berth OPS scope, compliance hours,
   and Article 23 penalty accounting, plus auxiliary marine diesel fuel/emissions
   avoidance (CO2, NOx, SOx, PM2.5) and baseline-delta financial KPIs.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# ---------------------------------------------------------------------------
# Standards & physical defaults
# ---------------------------------------------------------------------------
_EPS: float = 1e-12

VALID_OPS_TYPES: frozenset[str] = frozenset({"hvsc_6_6kv", "hvsc_11kv", "lvsc", "none"})
VALID_FREQUENCIES_HZ: frozenset[int] = frozenset({50, 60})
VALID_VESSEL_TYPES: frozenset[str] = frozenset(
    {"container", "passenger", "roro", "tanker", "bulk", "other"}
)
FUELEU_IN_SCOPE_VESSEL_TYPES: frozenset[str] = frozenset({"container", "passenger"})

_DEFAULT_TRANSFORMER_EFFICIENCY: float = 0.98
_DEFAULT_SFC_EFFICIENCY: float = 0.96
_DEFAULT_STANDBY_LOSS_KW: float = 0.0

_DEFAULT_BESS_ETA_CHARGE: float = 0.95
_DEFAULT_BESS_ETA_DISCHARGE: float = 0.95
_DEFAULT_BESS_SOC_MIN: float = 0.10
_DEFAULT_BESS_SOC_MAX: float = 0.90
_DEFAULT_BESS_SOC_INIT: float = 0.50

_DEFAULT_ELECTRICITY_PRICE_EUR_PER_KWH: float = 0.15
_DEFAULT_EXPORT_PRICE_EUR_PER_KWH: float = 0.05
_DEFAULT_DEMAND_CHARGE_EUR_PER_KW: float = 0.0
_DEFAULT_DIESEL_PRICE_EUR_PER_L: float = 0.90
_DEFAULT_CARBON_PRICE_EUR_PER_TONNE: float = 75.0
_DEFAULT_GRID_CO2_KG_PER_KWH: float = 0.295

# IMO Fourth GHG Study / EU Sulphur Directive (0.10% S MGO at EU berth)
_DEFAULT_SFOC_G_PER_KWH: float = 215.0
_DEFAULT_DIESEL_DENSITY_KG_PER_L: float = 0.85
_DEFAULT_DIESEL_LHV_KWH_PER_KG: float = 11.86
_DEFAULT_DIESEL_CO2_KG_PER_KG_FUEL: float = 3.206
_DEFAULT_AUX_NOX_G_PER_KWH: float = 11.0
_DEFAULT_AUX_SOX_G_PER_KWH: float = 0.43
_DEFAULT_AUX_PM25_G_PER_KWH: float = 0.30

# Regulation (EU) 2023/1805 (FuelEU Maritime)
_DEFAULT_FUELEU_MIN_GROSS_TONNAGE: float = 5000.0
_DEFAULT_FUELEU_MIN_STAY_HOURS: float = 2.0
_DEFAULT_FUELEU_PENALTY_EUR_PER_KWH: float = 1.50
_DEFAULT_HOURS_PER_YEAR: float = 8760.0


# ---------------------------------------------------------------------------
# Internal validated data structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _BerthSpec:
    berth_id: str
    ops_type: str
    max_power_kw: float
    grid_frequency_hz: int
    transformer_efficiency: float
    sfc_efficiency: float
    standby_loss_kw: float


@dataclass(frozen=True)
class _VesselCallSpec:
    call_id: str
    berth_id: str
    vessel_type: str
    gross_tonnage: float
    arrival_step: int
    departure_step: int
    berth_load_kw: float
    vessel_frequency_hz: int
    ops_ready: bool
    connect_steps: int
    disconnect_steps: int


@dataclass(frozen=True)
class _BessSpec:
    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    eta_charge: float
    eta_discharge: float
    soc_min: float
    soc_max: float
    soc_init: float
    peak_shave_target_kw: float | None
    charge_price_threshold_eur_per_kwh: float | None
    discharge_price_threshold_eur_per_kwh: float | None

    @property
    def active(self) -> bool:
        return self.capacity_kwh > 0.0 and (
            self.max_charge_kw > 0.0 or self.max_discharge_kw > 0.0
        )


@dataclass(frozen=True)
class _DieselFactors:
    sfoc_g_per_kwh: float
    density_kg_per_l: float
    lhv_kwh_per_kg: float
    co2_kg_per_kg_fuel: float
    nox_g_per_kwh: float
    sox_g_per_kwh: float
    pm25_g_per_kwh: float


@dataclass
class _CallAccumulator:
    ops_delivered_steps: list[float]
    ops_grid_draw_steps: list[float]
    ops_conv_loss_steps: list[float]
    ops_standby_loss_steps: list[float]
    aux_diesel_steps: list[float]
    compliant_hour_steps: list[float]
    non_compliant_hour_steps: list[float]
    allowed_transition_hour_steps: list[float]
    unmet_reasons: set[str]
    sfc_engaged_steps: int = 0


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _require_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    strictly_greater_than: float | None = None,
    max_value: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number (got {type(value).__name__})")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if strictly_greater_than is not None and fval <= strictly_greater_than:
        raise ValueError(f"{name} must be > {strictly_greater_than} (got {fval})")
    if min_value is not None and fval < min_value:
        raise ValueError(f"{name} must be >= {min_value} (got {fval})")
    if max_value is not None and fval > max_value:
        raise ValueError(f"{name} must be <= {max_value} (got {fval})")
    return fval


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer (got {type(value).__name__})")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value} (got {value})")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value} (got {value})")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool (got {type(value).__name__})")
    return value


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_frequency_hz(value: Any, name: str) -> int:
    fval = _require_float(value, name)
    if fval == 50.0:
        return 50
    if fval == 60.0:
        return 60
    raise ValueError(f"{name} must be 50 or 60 Hz (got {value!r})")


def _require_efficiency(value: Any, name: str) -> float:
    return _require_float(value, name, strictly_greater_than=0.0, max_value=1.0)


def _resolve_series(
    raw: Any,
    name: str,
    horizon_steps: int,
    default_scalar: float,
    *,
    min_value: float | None = None,
) -> list[float]:
    if raw is None:
        return [default_scalar] * horizon_steps
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        scalar = _require_float(raw, name, min_value=min_value)
        return [scalar] * horizon_steps
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ValueError(
            f"{name} must be a finite number or a sequence of length {horizon_steps}"
        )
    if len(raw) != horizon_steps:
        raise ValueError(
            f"{name} length ({len(raw)}) must match horizon_steps ({horizon_steps})"
        )
    return [
        _require_float(item, f"{name}[{idx}]", min_value=min_value)
        for idx, item in enumerate(raw)
    ]


def _snap_zero(value: float) -> float:
    return 0.0 if abs(value) < _EPS else value


def _neumaier_add(total: float, comp: float, value: float) -> tuple[float, float]:
    """Single step of Neumaier compensated summation."""
    t = total + value
    if abs(total) >= abs(value):
        comp += (total - t) + value
    else:
        comp += (value - t) + total
    return t, comp


def _median(values: Sequence[float]) -> float:
    n = len(values)
    if n == 0:
        return 0.0
    ordered = sorted(values)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


# ---------------------------------------------------------------------------
# Pure sub-calculators (public API)
# ---------------------------------------------------------------------------
def calculate_ops_conversion_chain(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute ISO/IEC/IEEE 80005-1/-3 shore-power conversion efficiency and grid draw.

    Args:
        params: Dict with keys:
            - ``ops_type``: ``"hvsc_6_6kv" | "hvsc_11kv" | "lvsc" | "none"``.
            - ``delivered_ops_kw``: Vessel-side shore power delivered (kW, >= 0).
            - ``grid_frequency_hz``: Shore grid frequency (50 or 60 Hz, default 50).
            - ``vessel_frequency_hz``: Vessel electrical frequency (50 or 60 Hz, default 60).
            - ``transformer_efficiency``: Isolation transformer efficiency in (0, 1] (default 0.98).
            - ``sfc_efficiency``: Static frequency converter efficiency in (0, 1] (default 0.96).
            - ``standby_loss_kw``: Energized berth standby loss (kW, >= 0, default 0.0).

    Returns:
        Dict with ``ops_type``, ``sfc_engaged``, ``conversion_efficiency``,
        ``delivered_ops_kw``, ``conversion_loss_kw``, ``standby_loss_kw``,
        and ``ops_grid_draw_kw``.
    """
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping")

    ops_type = params.get("ops_type", "hvsc_6_6kv")
    if not isinstance(ops_type, str) or ops_type not in VALID_OPS_TYPES:
        raise ValueError(
            f"ops_type must be one of {sorted(VALID_OPS_TYPES)} (got {ops_type!r})"
        )

    delivered_kw = _require_float(
        params.get("delivered_ops_kw", 0.0), "delivered_ops_kw", min_value=0.0
    )
    grid_freq = _require_frequency_hz(
        params.get("grid_frequency_hz", 50), "grid_frequency_hz"
    )
    vessel_freq = _require_frequency_hz(
        params.get("vessel_frequency_hz", 60), "vessel_frequency_hz"
    )
    eta_tx = _require_efficiency(
        params.get("transformer_efficiency", _DEFAULT_TRANSFORMER_EFFICIENCY),
        "transformer_efficiency",
    )
    eta_sfc = _require_efficiency(
        params.get("sfc_efficiency", _DEFAULT_SFC_EFFICIENCY),
        "sfc_efficiency",
    )
    standby_kw = _require_float(
        params.get("standby_loss_kw", _DEFAULT_STANDBY_LOSS_KW),
        "standby_loss_kw",
        min_value=0.0,
    )

    if ops_type == "none":
        if delivered_kw > 0.0:
            raise ValueError("delivered_ops_kw must be 0 when ops_type is 'none'")
        if standby_kw > 0.0:
            raise ValueError("standby_loss_kw must be 0 when ops_type is 'none'")
        return {
            "ops_type": ops_type,
            "sfc_engaged": False,
            "conversion_efficiency": 0.0,
            "delivered_ops_kw": 0.0,
            "conversion_loss_kw": 0.0,
            "standby_loss_kw": 0.0,
            "ops_grid_draw_kw": 0.0,
        }

    sfc_engaged = vessel_freq != grid_freq
    eta_total = eta_tx * eta_sfc if sfc_engaged else eta_tx

    if delivered_kw <= _EPS:
        return {
            "ops_type": ops_type,
            "sfc_engaged": sfc_engaged,
            "conversion_efficiency": eta_total,
            "delivered_ops_kw": 0.0,
            "conversion_loss_kw": 0.0,
            "standby_loss_kw": 0.0,
            "ops_grid_draw_kw": 0.0,
        }

    gross_before_standby_kw = delivered_kw / eta_total
    conversion_loss_kw = gross_before_standby_kw - delivered_kw
    ops_grid_draw_kw = gross_before_standby_kw + standby_kw

    return {
        "ops_type": ops_type,
        "sfc_engaged": sfc_engaged,
        "conversion_efficiency": eta_total,
        "delivered_ops_kw": delivered_kw,
        "conversion_loss_kw": _snap_zero(conversion_loss_kw),
        "standby_loss_kw": standby_kw,
        "ops_grid_draw_kw": ops_grid_draw_kw,
    }


def evaluate_fueleu_maritime_call(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate EU FuelEU Maritime (Regulation (EU) 2023/1805) compliance for a call.

    Args:
        params: Dict with keys:
            - ``vessel_type``: Vessel category string.
            - ``gross_tonnage``: Vessel gross tonnage (> 0).
            - ``berth_duration_hours``: Total time at berth (hours, > 0).
            - ``berth_load_kw``: Established electrical power demand at berth (kW, >= 0).
            - ``non_compliant_hours``: Hours at berth in non-compliance (>= 0, default 0.0).
            - ``compliant_hours``: Compliant hours at berth (>= 0, default 0.0).
            - ``allowed_transition_hours``: Allowed connect/disconnect hours (>= 0, default 0.0).
            - ``fueleu_penalty_eur_per_kwh``: Art. 23 penalty rate (EUR/kWh, default 1.50).
            - ``fueleu_min_gross_tonnage``: Scope GT threshold (default 5000.0).
            - ``fueleu_min_stay_hours``: Scope minimum stay threshold (hours, default 2.0).
            - ``round_up_non_compliant_hours``: Whether to ceil non-compliant hours (default False).

    Returns:
        Dict with ``fueleu_in_scope``, ``exemption_reasons``, ``compliant_hours``,
        ``allowed_transition_hours``, ``non_compliant_hours``,
        ``fueleu_penalty_eur``, and ``baseline_fueleu_penalty_eur``.
    """
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping")

    vessel_type = params.get("vessel_type")
    if not isinstance(vessel_type, str) or vessel_type not in VALID_VESSEL_TYPES:
        raise ValueError(
            f"vessel_type must be one of {sorted(VALID_VESSEL_TYPES)} (got {vessel_type!r})"
        )

    gross_tonnage = _require_float(
        params.get("gross_tonnage"), "gross_tonnage", strictly_greater_than=0.0
    )
    berth_duration_hours = _require_float(
        params.get("berth_duration_hours"),
        "berth_duration_hours",
        strictly_greater_than=0.0,
    )
    berth_load_kw = _require_float(
        params.get("berth_load_kw", 0.0), "berth_load_kw", min_value=0.0
    )
    compliant_hours = _require_float(
        params.get("compliant_hours", 0.0), "compliant_hours", min_value=0.0
    )
    allowed_transition_hours = _require_float(
        params.get("allowed_transition_hours", 0.0),
        "allowed_transition_hours",
        min_value=0.0,
    )
    non_compliant_hours = _require_float(
        params.get("non_compliant_hours", 0.0), "non_compliant_hours", min_value=0.0
    )
    penalty_rate = _require_float(
        params.get("fueleu_penalty_eur_per_kwh", _DEFAULT_FUELEU_PENALTY_EUR_PER_KWH),
        "fueleu_penalty_eur_per_kwh",
        min_value=0.0,
    )
    min_gt = _require_float(
        params.get("fueleu_min_gross_tonnage", _DEFAULT_FUELEU_MIN_GROSS_TONNAGE),
        "fueleu_min_gross_tonnage",
        strictly_greater_than=0.0,
    )
    min_stay = _require_float(
        params.get("fueleu_min_stay_hours", _DEFAULT_FUELEU_MIN_STAY_HOURS),
        "fueleu_min_stay_hours",
        min_value=0.0,
    )
    round_up = _require_bool(
        params.get("round_up_non_compliant_hours", False),
        "round_up_non_compliant_hours",
    )

    if (
        compliant_hours + allowed_transition_hours + non_compliant_hours
        > berth_duration_hours + 1e-9 * max(1.0, berth_duration_hours)
    ):
        raise ValueError(
            "compliant_hours + allowed_transition_hours + non_compliant_hours "
            f"cannot exceed berth_duration_hours ({berth_duration_hours})"
        )

    exemption_reasons: list[str] = []
    if vessel_type not in FUELEU_IN_SCOPE_VESSEL_TYPES:
        exemption_reasons.append("vessel_type_exempt")
    if gross_tonnage < min_gt:
        exemption_reasons.append("below_gross_tonnage_threshold")
    if berth_duration_hours + _EPS < min_stay:
        exemption_reasons.append("stay_below_minimum_hours_threshold")

    in_scope = len(exemption_reasons) == 0
    if not in_scope:
        return {
            "fueleu_in_scope": False,
            "exemption_reasons": exemption_reasons,
            "compliant_hours": 0.0,
            "allowed_transition_hours": 0.0,
            "non_compliant_hours": 0.0,
            "fueleu_penalty_eur": 0.0,
            "baseline_fueleu_penalty_eur": 0.0,
        }

    eff_non_compliant = _snap_zero(non_compliant_hours)
    penalty_hours = (
        float(math.ceil(eff_non_compliant - _EPS))
        if (round_up and eff_non_compliant > 0.0)
        else eff_non_compliant
    )
    baseline_penalty_hours = (
        float(math.ceil(berth_duration_hours - _EPS))
        if (round_up and berth_duration_hours > 0.0)
        else berth_duration_hours
    )

    fueleu_penalty_eur = penalty_rate * berth_load_kw * penalty_hours
    baseline_fueleu_penalty_eur = (
        penalty_rate * berth_load_kw * baseline_penalty_hours
        if berth_load_kw > 0.0
        else 0.0
    )

    return {
        "fueleu_in_scope": True,
        "exemption_reasons": [],
        "compliant_hours": _snap_zero(compliant_hours),
        "allowed_transition_hours": _snap_zero(allowed_transition_hours),
        "non_compliant_hours": eff_non_compliant,
        "fueleu_penalty_eur": _snap_zero(fueleu_penalty_eur),
        "baseline_fueleu_penalty_eur": _snap_zero(baseline_fueleu_penalty_eur),
    }


def calculate_auxiliary_diesel_emissions(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute marine auxiliary diesel fuel consumption and pollutant emissions.

    Args:
        params: Dict with keys:
            - ``aux_diesel_kwh``: Electrical energy generated by vessel auxiliary diesel (kWh, >= 0).
            - ``specific_fuel_oil_g_per_kwh``: SFOC (g fuel / kWh_e, > 0, default 215.0).
            - ``diesel_density_kg_per_l``: MGO density (kg/L, > 0, default 0.85).
            - ``diesel_lhv_kwh_per_kg``: Lower heating value (kWh_th/kg, > 0, default 11.86).
            - ``diesel_co2_kg_per_kg_fuel``: CO2 factor (kg CO2 / kg fuel, >= 0, default 3.206).
            - ``aux_nox_g_per_kwh``: NOx emission factor (g/kWh_e, >= 0, default 11.0).
            - ``aux_sox_g_per_kwh``: SOx emission factor (g/kWh_e, >= 0, default 0.43).
            - ``aux_pm25_g_per_kwh``: PM2.5 emission factor (g/kWh_e, >= 0, default 0.30).

    Returns:
        Dict with ``fuel_kg``, ``fuel_l``, ``fuel_thermal_mwh``, ``co2_kg``,
        ``nox_kg``, ``sox_kg``, and ``pm25_kg``.
    """
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping")

    aux_kwh = _require_float(
        params.get("aux_diesel_kwh", 0.0), "aux_diesel_kwh", min_value=0.0
    )
    factors = _parse_diesel_factors(params)
    return _compute_diesel_metrics(aux_kwh, factors)


def _parse_diesel_factors(params: Mapping[str, Any]) -> _DieselFactors:
    return _DieselFactors(
        sfoc_g_per_kwh=_require_float(
            params.get("specific_fuel_oil_g_per_kwh", _DEFAULT_SFOC_G_PER_KWH),
            "specific_fuel_oil_g_per_kwh",
            strictly_greater_than=0.0,
        ),
        density_kg_per_l=_require_float(
            params.get("diesel_density_kg_per_l", _DEFAULT_DIESEL_DENSITY_KG_PER_L),
            "diesel_density_kg_per_l",
            strictly_greater_than=0.0,
        ),
        lhv_kwh_per_kg=_require_float(
            params.get("diesel_lhv_kwh_per_kg", _DEFAULT_DIESEL_LHV_KWH_PER_KG),
            "diesel_lhv_kwh_per_kg",
            strictly_greater_than=0.0,
        ),
        co2_kg_per_kg_fuel=_require_float(
            params.get("diesel_co2_kg_per_kg_fuel", _DEFAULT_DIESEL_CO2_KG_PER_KG_FUEL),
            "diesel_co2_kg_per_kg_fuel",
            min_value=0.0,
        ),
        nox_g_per_kwh=_require_float(
            params.get("aux_nox_g_per_kwh", _DEFAULT_AUX_NOX_G_PER_KWH),
            "aux_nox_g_per_kwh",
            min_value=0.0,
        ),
        sox_g_per_kwh=_require_float(
            params.get("aux_sox_g_per_kwh", _DEFAULT_AUX_SOX_G_PER_KWH),
            "aux_sox_g_per_kwh",
            min_value=0.0,
        ),
        pm25_g_per_kwh=_require_float(
            params.get("aux_pm25_g_per_kwh", _DEFAULT_AUX_PM25_G_PER_KWH),
            "aux_pm25_g_per_kwh",
            min_value=0.0,
        ),
    )


def _compute_diesel_metrics(
    aux_kwh: float, factors: _DieselFactors
) -> dict[str, float]:
    fuel_kg = aux_kwh * (factors.sfoc_g_per_kwh / 1000.0)
    fuel_l = fuel_kg / factors.density_kg_per_l
    fuel_thermal_mwh = (fuel_kg * factors.lhv_kwh_per_kg) / 1000.0
    co2_kg = fuel_kg * factors.co2_kg_per_kg_fuel
    nox_kg = aux_kwh * (factors.nox_g_per_kwh / 1000.0)
    sox_kg = aux_kwh * (factors.sox_g_per_kwh / 1000.0)
    pm25_kg = aux_kwh * (factors.pm25_g_per_kwh / 1000.0)
    return {
        "fuel_kg": fuel_kg,
        "fuel_l": fuel_l,
        "fuel_thermal_mwh": fuel_thermal_mwh,
        "co2_kg": co2_kg,
        "nox_kg": nox_kg,
        "sox_kg": sox_kg,
        "pm25_kg": pm25_kg,
    }


# ---------------------------------------------------------------------------
# Input parsers for full simulation
# ---------------------------------------------------------------------------
def _parse_berths(raw_berths: Any) -> dict[str, _BerthSpec]:
    if not isinstance(raw_berths, Sequence) or isinstance(raw_berths, (str, bytes)):
        raise ValueError("berths must be a sequence of berth mappings")

    berths: dict[str, _BerthSpec] = {}
    for idx, item in enumerate(raw_berths):
        if not isinstance(item, Mapping):
            raise ValueError(f"berths[{idx}] must be a mapping")
        berth_id = _require_non_empty_str(
            item.get("berth_id"), f"berths[{idx}].berth_id"
        )
        if berth_id in berths:
            raise ValueError(f"Duplicate berth_id {berth_id!r}")

        ops_type = item.get("ops_type")
        if not isinstance(ops_type, str) or ops_type not in VALID_OPS_TYPES:
            raise ValueError(
                f"berths[{idx}].ops_type must be one of {sorted(VALID_OPS_TYPES)} "
                f"(got {ops_type!r})"
            )

        if ops_type == "none":
            max_power_kw = _require_float(
                item.get("max_power_kw", 0.0),
                f"berths[{idx}].max_power_kw",
                min_value=0.0,
                max_value=0.0,
            )
            standby_loss_kw = _require_float(
                item.get("standby_loss_kw", 0.0),
                f"berths[{idx}].standby_loss_kw",
                min_value=0.0,
                max_value=0.0,
            )
        else:
            if "max_power_kw" not in item:
                raise ValueError(
                    f"berths[{idx}].max_power_kw is required when ops_type != 'none'"
                )
            max_power_kw = _require_float(
                item["max_power_kw"],
                f"berths[{idx}].max_power_kw",
                strictly_greater_than=0.0,
            )
            standby_loss_kw = _require_float(
                item.get("standby_loss_kw", _DEFAULT_STANDBY_LOSS_KW),
                f"berths[{idx}].standby_loss_kw",
                min_value=0.0,
            )

        grid_freq = _require_frequency_hz(
            item.get("grid_frequency_hz", 50), f"berths[{idx}].grid_frequency_hz"
        )
        eta_tx = _require_efficiency(
            item.get("transformer_efficiency", _DEFAULT_TRANSFORMER_EFFICIENCY),
            f"berths[{idx}].transformer_efficiency",
        )
        eta_sfc = _require_efficiency(
            item.get("sfc_efficiency", _DEFAULT_SFC_EFFICIENCY),
            f"berths[{idx}].sfc_efficiency",
        )

        berths[berth_id] = _BerthSpec(
            berth_id=berth_id,
            ops_type=ops_type,
            max_power_kw=max_power_kw,
            grid_frequency_hz=grid_freq,
            transformer_efficiency=eta_tx,
            sfc_efficiency=eta_sfc,
            standby_loss_kw=standby_loss_kw,
        )
    return berths


def _parse_vessel_calls(
    raw_calls: Any,
    berths: Mapping[str, _BerthSpec],
    horizon_steps: int,
) -> list[_VesselCallSpec]:
    if raw_calls is None:
        return []
    if not isinstance(raw_calls, Sequence) or isinstance(raw_calls, (str, bytes)):
        raise ValueError("vessel_calls must be a sequence of vessel call mappings")

    calls: list[_VesselCallSpec] = []
    seen_call_ids: set[str] = set()
    by_berth: dict[str, list[_VesselCallSpec]] = {}

    for idx, item in enumerate(raw_calls):
        if not isinstance(item, Mapping):
            raise ValueError(f"vessel_calls[{idx}] must be a mapping")

        call_id = _require_non_empty_str(
            item.get("call_id"), f"vessel_calls[{idx}].call_id"
        )
        if call_id in seen_call_ids:
            raise ValueError(f"Duplicate call_id {call_id!r}")
        seen_call_ids.add(call_id)

        berth_id = _require_non_empty_str(
            item.get("berth_id"), f"vessel_calls[{idx}].berth_id"
        )
        if berth_id not in berths:
            raise ValueError(
                f"vessel_calls[{idx}].berth_id {berth_id!r} not found in berths"
            )

        vessel_type = item.get("vessel_type")
        if not isinstance(vessel_type, str) or vessel_type not in VALID_VESSEL_TYPES:
            raise ValueError(
                f"vessel_calls[{idx}].vessel_type must be one of "
                f"{sorted(VALID_VESSEL_TYPES)} (got {vessel_type!r})"
            )

        gross_tonnage = _require_float(
            item.get("gross_tonnage"),
            f"vessel_calls[{idx}].gross_tonnage",
            strictly_greater_than=0.0,
        )
        arrival_step = _require_int(
            item.get("arrival_step"),
            f"vessel_calls[{idx}].arrival_step",
            min_value=0,
            max_value=horizon_steps - 1,
        )
        departure_step = _require_int(
            item.get("departure_step"),
            f"vessel_calls[{idx}].departure_step",
            min_value=1,
            max_value=horizon_steps,
        )
        if arrival_step >= departure_step:
            raise ValueError(
                f"vessel_calls[{idx}] ({call_id!r}): arrival_step ({arrival_step}) "
                f"must be < departure_step ({departure_step})"
            )

        berth_load_kw = _require_float(
            item.get("berth_load_kw"),
            f"vessel_calls[{idx}].berth_load_kw",
            min_value=0.0,
        )
        vessel_freq = _require_frequency_hz(
            item.get("vessel_frequency_hz", 60),
            f"vessel_calls[{idx}].vessel_frequency_hz",
        )
        ops_ready = _require_bool(
            item.get("ops_ready", True), f"vessel_calls[{idx}].ops_ready"
        )
        connect_steps = _require_int(
            item.get("connect_steps", 0),
            f"vessel_calls[{idx}].connect_steps",
            min_value=0,
        )
        disconnect_steps = _require_int(
            item.get("disconnect_steps", 0),
            f"vessel_calls[{idx}].disconnect_steps",
            min_value=0,
        )
        stay_steps = departure_step - arrival_step
        if connect_steps + disconnect_steps > stay_steps:
            raise ValueError(
                f"vessel_calls[{idx}] ({call_id!r}): connect_steps ({connect_steps}) + "
                f"disconnect_steps ({disconnect_steps}) exceeds stay length ({stay_steps})"
            )

        spec = _VesselCallSpec(
            call_id=call_id,
            berth_id=berth_id,
            vessel_type=vessel_type,
            gross_tonnage=gross_tonnage,
            arrival_step=arrival_step,
            departure_step=departure_step,
            berth_load_kw=berth_load_kw,
            vessel_frequency_hz=vessel_freq,
            ops_ready=ops_ready,
            connect_steps=connect_steps,
            disconnect_steps=disconnect_steps,
        )
        calls.append(spec)
        by_berth.setdefault(berth_id, []).append(spec)

    # Enforce strict non-overlapping intervals on each berth
    for berth_id, berth_calls in by_berth.items():
        berth_calls.sort(key=lambda c: (c.arrival_step, c.departure_step))
        for prev, curr in zip(berth_calls, berth_calls[1:], strict=False):
            if curr.arrival_step < prev.departure_step:
                raise ValueError(
                    f"Overlapping vessel calls on berth {berth_id!r}: "
                    f"{prev.call_id!r} [{prev.arrival_step}, {prev.departure_step}) "
                    f"overlaps {curr.call_id!r} [{curr.arrival_step}, {curr.departure_step})"
                )

    return calls


def _parse_bess(raw_bess: Any) -> _BessSpec:
    if raw_bess is None:
        return _BessSpec(
            capacity_kwh=0.0,
            max_charge_kw=0.0,
            max_discharge_kw=0.0,
            eta_charge=_DEFAULT_BESS_ETA_CHARGE,
            eta_discharge=_DEFAULT_BESS_ETA_DISCHARGE,
            soc_min=0.0,
            soc_max=1.0,
            soc_init=0.0,
            peak_shave_target_kw=None,
            charge_price_threshold_eur_per_kwh=None,
            discharge_price_threshold_eur_per_kwh=None,
        )
    if not isinstance(raw_bess, Mapping):
        raise ValueError("bess must be a mapping or None")

    capacity_kwh = _require_float(
        raw_bess.get("capacity_kwh", 0.0), "bess.capacity_kwh", min_value=0.0
    )
    max_charge_kw = _require_float(
        raw_bess.get("max_charge_kw", 0.0), "bess.max_charge_kw", min_value=0.0
    )
    max_discharge_kw = _require_float(
        raw_bess.get("max_discharge_kw", 0.0), "bess.max_discharge_kw", min_value=0.0
    )
    eta_charge = _require_efficiency(
        raw_bess.get("eta_charge", _DEFAULT_BESS_ETA_CHARGE), "bess.eta_charge"
    )
    eta_discharge = _require_efficiency(
        raw_bess.get("eta_discharge", _DEFAULT_BESS_ETA_DISCHARGE),
        "bess.eta_discharge",
    )
    soc_min = _require_float(
        raw_bess.get("soc_min", _DEFAULT_BESS_SOC_MIN),
        "bess.soc_min",
        min_value=0.0,
        max_value=1.0,
    )
    soc_max = _require_float(
        raw_bess.get("soc_max", _DEFAULT_BESS_SOC_MAX),
        "bess.soc_max",
        min_value=0.0,
        max_value=1.0,
    )
    soc_init = _require_float(
        raw_bess.get("soc_init", _DEFAULT_BESS_SOC_INIT),
        "bess.soc_init",
        min_value=0.0,
        max_value=1.0,
    )
    if not (soc_min <= soc_init <= soc_max):
        raise ValueError(
            f"BESS SoC bounds must satisfy 0 <= soc_min <= soc_init <= soc_max <= 1 "
            f"(got soc_min={soc_min}, soc_init={soc_init}, soc_max={soc_max})"
        )

    peak_target_raw = raw_bess.get("peak_shave_target_kw")
    peak_shave_target_kw = (
        None
        if peak_target_raw is None
        else _require_float(peak_target_raw, "bess.peak_shave_target_kw", min_value=0.0)
    )
    ch_price_raw = raw_bess.get("charge_price_threshold_eur_per_kwh")
    charge_price_threshold = (
        None
        if ch_price_raw is None
        else _require_float(ch_price_raw, "bess.charge_price_threshold_eur_per_kwh")
    )
    dis_price_raw = raw_bess.get("discharge_price_threshold_eur_per_kwh")
    discharge_price_threshold = (
        None
        if dis_price_raw is None
        else _require_float(dis_price_raw, "bess.discharge_price_threshold_eur_per_kwh")
    )

    return _BessSpec(
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_charge_kw,
        max_discharge_kw=max_discharge_kw,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_init=soc_init,
        peak_shave_target_kw=peak_shave_target_kw,
        charge_price_threshold_eur_per_kwh=charge_price_threshold,
        discharge_price_threshold_eur_per_kwh=discharge_price_threshold,
    )


# ---------------------------------------------------------------------------
# BESS & OPS dispatch helpers
# ---------------------------------------------------------------------------
def _safe_max_discharge_kw(
    e_init: float,
    e_delta_sum: float,
    e_delta_comp: float,
    e_min: float,
    max_discharge_kw: float,
    eta_discharge: float,
    step_hours: float,
) -> float:
    e_now = e_init + e_delta_sum + e_delta_comp
    avail_kwh = e_now - e_min
    if avail_kwh <= _EPS or max_discharge_kw <= 0.0:
        return 0.0
    p_max = min(max_discharge_kw, avail_kwh * eta_discharge / step_hours)
    for _ in range(8):
        delta_e = -(p_max / eta_discharge) * step_hours
        cand_sum, cand_comp = _neumaier_add(e_delta_sum, e_delta_comp, delta_e)
        if (e_init + cand_sum + cand_comp) >= e_min:
            return p_max
        p_max = math.nextafter(p_max, 0.0)
    # Margin is at ULP noise floor relative to e_min: back off cleanly
    p_backoff = p_max * (1.0 - 1e-12)
    delta_e = -(p_backoff / eta_discharge) * step_hours
    cand_sum, cand_comp = _neumaier_add(e_delta_sum, e_delta_comp, delta_e)
    return p_backoff if (e_init + cand_sum + cand_comp) >= e_min else 0.0


def _safe_max_charge_kw(
    e_init: float,
    e_delta_sum: float,
    e_delta_comp: float,
    e_max: float,
    max_charge_kw: float,
    eta_charge: float,
    step_hours: float,
) -> float:
    e_now = e_init + e_delta_sum + e_delta_comp
    headroom_kwh = e_max - e_now
    if headroom_kwh <= _EPS or max_charge_kw <= 0.0:
        return 0.0
    p_max = min(max_charge_kw, headroom_kwh / (eta_charge * step_hours))
    for _ in range(8):
        delta_e = p_max * eta_charge * step_hours
        cand_sum, cand_comp = _neumaier_add(e_delta_sum, e_delta_comp, delta_e)
        if (e_init + cand_sum + cand_comp) <= e_max:
            return p_max
        p_max = math.nextafter(p_max, 0.0)
    p_backoff = p_max * (1.0 - 1e-12)
    delta_e = p_backoff * eta_charge * step_hours
    cand_sum, cand_comp = _neumaier_add(e_delta_sum, e_delta_comp, delta_e)
    return p_backoff if (e_init + cand_sum + cand_comp) <= e_max else 0.0


def _derive_peak_shave_target_kw(
    ops_desired_grid_kw: Sequence[float],
    pv_series: Sequence[float],
    import_prices: Sequence[float],
    charge_price_limit: float,
    bess: _BessSpec,
    substation_limit_kw: float,
    step_hours: float,
) -> float:
    """Derive a deterministic, forward-SoC-feasible peak-shaving target (kW)."""
    if bess.peak_shave_target_kw is not None:
        return min(bess.peak_shave_target_kw, substation_limit_kw)

    n_steps = len(ops_desired_grid_kw)
    if n_steps == 0 or bess.max_discharge_kw <= 0.0:
        return 0.0

    bess_dis_price_thr = bess.discharge_price_threshold_eur_per_kwh
    max_net = 0.0
    step_data: list[tuple[float, float, float, bool, bool]] = []
    for t in range(n_steps):
        ops_kw = ops_desired_grid_kw[t]
        pv_kw = pv_series[t]
        net_kw = ops_kw - pv_kw
        if net_kw > max_net:
            max_net = net_kw
        price = import_prices[t]
        allow_grid_charge = price <= charge_price_limit
        price_dis_active = (
            bess_dis_price_thr is not None and price >= bess_dis_price_thr - _EPS
        )
        step_data.append((ops_kw, pv_kw, net_kw, allow_grid_charge, price_dis_active))

    if max_net <= _EPS:
        return 0.0

    e_init = bess.soc_init * bess.capacity_kwh
    e_min = bess.soc_min * bess.capacity_kwh
    e_max = bess.soc_max * bess.capacity_kwh
    if e_max - e_min <= _EPS:
        return min(max_net, substation_limit_kw)

    low = max(0.0, max_net - bess.max_discharge_kw)
    high = min(max_net, substation_limit_kw)
    if low >= high:
        return high

    bess_max_ch = bess.max_charge_kw
    bess_max_dis = bess.max_discharge_kw
    ch_energy_scale = bess.eta_charge * step_hours
    dis_power_scale = bess.eta_discharge / step_hours
    dis_energy_scale = step_hours / bess.eta_discharge

    def _feasible(target_kw: float) -> bool:
        e_curr = e_init
        charge_ceiling_kw = min(substation_limit_kw, target_kw)
        for (
            ops_kw,
            pv_kw,
            net_kw,
            allow_grid_charge,
            price_dis_active,
        ) in step_data:
            if net_kw > _EPS:
                avail_kwh = e_curr - e_min
                max_dis_now = (
                    0.0
                    if avail_kwh <= _EPS
                    else min(bess_max_dis, avail_kwh * dis_power_scale)
                )
                peak_need_kw = max(0.0, net_kw - target_kw)
                if peak_need_kw > _EPS and peak_need_kw > max_dis_now:
                    return False

                price_need_kw = net_kw if price_dis_active else 0.0
                desired_dis_kw = min(net_kw, max(peak_need_kw, price_need_kw))
                dis_kw = (
                    _snap_zero(min(desired_dis_kw, max_dis_now))
                    if max_dis_now > _EPS
                    else 0.0
                )
                if dis_kw > 0.0:
                    e_curr = max(e_min, e_curr - dis_kw * dis_energy_scale)
                elif allow_grid_charge and net_kw < charge_ceiling_kw - _EPS:
                    headroom_kwh = e_max - e_curr
                    max_ch_now = (
                        0.0
                        if (headroom_kwh <= _EPS or bess_max_ch <= 0.0)
                        else min(bess_max_ch, headroom_kwh / ch_energy_scale)
                    )
                    if max_ch_now > _EPS:
                        ch_kw = _snap_zero(min(charge_ceiling_kw - net_kw, max_ch_now))
                        if ch_kw > 0.0:
                            e_curr = min(e_max, e_curr + ch_kw * ch_energy_scale)
            else:
                pv_surp = max(0.0, pv_kw - ops_kw)
                headroom_kwh = e_max - e_curr
                max_ch_now = (
                    0.0
                    if (headroom_kwh <= _EPS or bess_max_ch <= 0.0)
                    else min(bess_max_ch, headroom_kwh / ch_energy_scale)
                )
                if max_ch_now > _EPS:
                    ch_pv = _snap_zero(min(pv_surp, max_ch_now))
                    rem_pv = max(0.0, pv_surp - ch_pv)
                    rem_ch = max(0.0, max_ch_now - ch_pv)
                    ch_grid = (
                        _snap_zero(min(charge_ceiling_kw, rem_ch))
                        if (
                            rem_pv <= _EPS
                            and rem_ch > _EPS
                            and allow_grid_charge
                            and charge_ceiling_kw > _EPS
                        )
                        else 0.0
                    )
                    ch_kw = _snap_zero(ch_pv + ch_grid)
                    if ch_kw > 0.0:
                        e_curr = min(e_max, e_curr + ch_kw * ch_energy_scale)
        return True

    if _feasible(low):
        return min(low, substation_limit_kw)
    if not _feasible(high):
        return high

    for _ in range(36):
        mid = 0.5 * (low + high)
        if _feasible(mid):
            high = mid
        else:
            low = mid

    return min(high, substation_limit_kw)


def _allocate_feeder_tier(
    tier_items: list[tuple[int, float, float, float, float]],
    budget_kw: float,
) -> tuple[dict[int, tuple[float, float]], float]:
    """Allocate grid-side power budget across OPS-eligible calls in one priority tier.

    Each item in ``tier_items`` is:
        ``(call_idx, desired_grid_kw, berth_capable_ops_kw, eta_total, standby_loss_kw)``

    Returns ``(allocations_by_call_idx, remaining_budget_kw)`` where each allocation
    is ``(delivered_ops_kw, actual_grid_draw_kw)``.
    """
    allocations: dict[int, tuple[float, float]] = {}
    if not tier_items or budget_kw <= _EPS:
        return allocations, max(0.0, budget_kw)

    total_desired = math.fsum(item[1] for item in tier_items)
    if total_desired <= budget_kw + _EPS:
        remaining = budget_kw
        for call_idx, desired_grid, capable_ops, eta_total, standby in tier_items:
            actual_grid = min(desired_grid, remaining)
            if actual_grid <= standby + _EPS:
                allocations[call_idx] = (0.0, 0.0)
                continue
            delivered = min(capable_ops, (actual_grid - standby) * eta_total)
            actual_grid = delivered / eta_total + standby
            if actual_grid > remaining:
                for _ in range(8):
                    delivered = math.nextafter(delivered, 0.0)
                    actual_grid = (
                        delivered / eta_total + standby if delivered > _EPS else 0.0
                    )
                    if actual_grid <= remaining:
                        break
                if actual_grid > remaining:
                    delivered = 0.0
                    actual_grid = 0.0
            remaining = max(0.0, remaining - actual_grid)
            allocations[call_idx] = (delivered, actual_grid)
        return allocations, remaining

    # Constrained tier: iteratively drop calls that cannot cover standby loss
    pending = list(tier_items)
    remaining_budget = budget_kw
    while pending and remaining_budget > _EPS:
        tier_desired = math.fsum(item[1] for item in pending)
        if tier_desired <= _EPS:
            break
        scale = min(1.0, remaining_budget / tier_desired)
        dropped_any = False
        survivors: list[tuple[int, float, float, float, float]] = []
        for item in pending:
            call_idx, desired_grid, _, _, standby = item
            share = desired_grid * scale
            if share <= standby + _EPS:
                allocations[call_idx] = (0.0, 0.0)
                dropped_any = True
            else:
                survivors.append(item)
        pending = survivors
        if not dropped_any:
            break

    if not pending or remaining_budget <= _EPS:
        return allocations, remaining_budget

    tier_desired = math.fsum(item[1] for item in pending)
    scale = min(1.0, remaining_budget / tier_desired)
    for call_idx, desired_grid, capable_ops, eta_total, standby in pending:
        alloc_grid = min(desired_grid * scale, remaining_budget)
        if alloc_grid <= standby + _EPS:
            allocations[call_idx] = (0.0, 0.0)
            continue
        delivered = min(capable_ops, (alloc_grid - standby) * eta_total)
        actual_grid = delivered / eta_total + standby
        if actual_grid > remaining_budget:
            delivered = max(0.0, (remaining_budget - standby) * eta_total)
            actual_grid = delivered / eta_total + standby if delivered > _EPS else 0.0
            if actual_grid == 0.0:
                delivered = 0.0
        remaining_budget = max(0.0, remaining_budget - actual_grid)
        allocations[call_idx] = (delivered, actual_grid)

    return allocations, remaining_budget


def _resolve_config_defaults(
    payload: Mapping[str, Any],
    config: CalculationConfig | None,
) -> tuple[float, float, float, float]:
    """Resolve grid CO2, import/export price, and hours/year defaults from config."""
    default_import = _DEFAULT_ELECTRICITY_PRICE_EUR_PER_KWH
    default_export = _DEFAULT_EXPORT_PRICE_EUR_PER_KWH
    default_grid_co2 = _DEFAULT_GRID_CO2_KG_PER_KWH
    hours_per_year = _DEFAULT_HOURS_PER_YEAR

    if config:
        tariffs_cfg = config.get("tariffs")
        if isinstance(tariffs_cfg, Mapping):
            if "flat_import_eur_kwh" in tariffs_cfg:
                default_import = _require_float(
                    tariffs_cfg["flat_import_eur_kwh"],
                    "config.tariffs.flat_import_eur_kwh",
                )
            if "flat_export_eur_kwh" in tariffs_cfg:
                default_export = _require_float(
                    tariffs_cfg["flat_export_eur_kwh"],
                    "config.tariffs.flat_export_eur_kwh",
                )

        kpi_cfg = config.get("kpi")
        if isinstance(kpi_cfg, Mapping):
            ef_map = kpi_cfg.get("emission_factor")
            if isinstance(ef_map, Mapping):
                country = str(payload.get("country", "EU")).upper()
                if country in ef_map:
                    default_grid_co2 = _require_float(
                        ef_map[country],
                        f"config.kpi.emission_factor.{country}",
                        min_value=0.0,
                    )
                elif "EU" in ef_map:
                    default_grid_co2 = _require_float(
                        ef_map["EU"],
                        "config.kpi.emission_factor.EU",
                        min_value=0.0,
                    )

        const_cfg = config.get("constants")
        if isinstance(const_cfg, Mapping) and "hours_per_year" in const_cfg:
            hours_per_year = _require_float(
                const_cfg["hours_per_year"],
                "config.constants.hours_per_year",
                strictly_greater_than=0.0,
            )

    return default_import, default_export, default_grid_co2, hours_per_year


# ---------------------------------------------------------------------------
# Main pure simulation engine
# ---------------------------------------------------------------------------
def simulate_port_cold_ironing(
    payload: Mapping[str, Any],
    config: CalculationConfig | None = None,
) -> dict[str, Any]:
    """Simulate a multi-berth ISO/IEC/IEEE 80005 port cold-ironing microgrid.

    Args:
        payload: Simulation input dictionary containing:
            - ``horizon_steps`` (int, >= 1): Number of simulation steps.
            - ``step_hours`` (float, > 0, default 1.0): Duration per step (hours).
            - ``substation_limit_kw`` (float, >= 0): Terminal feeder import capacity (kW).
            - ``berths`` (list[dict]): Berth OPS specifications (``berth_id``, ``ops_type``,
              ``max_power_kw``, ``grid_frequency_hz``, ``transformer_efficiency``,
              ``sfc_efficiency``, ``standby_loss_kw``).
            - ``vessel_calls`` (list[dict], optional): Vessel call schedules.
            - ``pv_generation_kw`` (list[float], optional): Local PV generation profile (kW).
            - ``bess`` (dict, optional): Shore-side BESS parameters.
            - Tariff, FuelEU Maritime, and diesel emission overrides (all optional).
            - ``include_timeseries`` (bool, default True): Include per-step series in output.
        config: Optional resolved ``CalculationConfig`` for default tariffs, emission
            factors, and hours per year.

    Returns:
        Dictionary containing ``energy_summary``, ``fueleu_maritime``, ``emissions``,
        ``financials``, ``berth_summaries``, ``call_results``, and (when enabled)
        ``timeseries``.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")

    horizon_steps = _require_int(
        payload.get("horizon_steps"), "horizon_steps", min_value=1
    )
    step_hours = _require_float(
        payload.get("step_hours", 1.0), "step_hours", strictly_greater_than=0.0
    )
    if "substation_limit_kw" not in payload:
        raise ValueError("substation_limit_kw is required")
    substation_limit_kw = _require_float(
        payload["substation_limit_kw"], "substation_limit_kw", min_value=0.0
    )

    berths = _parse_berths(payload.get("berths", []))
    calls = _parse_vessel_calls(payload.get("vessel_calls", []), berths, horizon_steps)
    bess = _parse_bess(payload.get("bess"))

    default_import, default_export, default_grid_co2, hours_per_year = (
        _resolve_config_defaults(payload, config)
    )

    pv_series = _resolve_series(
        payload.get("pv_generation_kw"),
        "pv_generation_kw",
        horizon_steps,
        0.0,
        min_value=0.0,
    )
    import_prices = _resolve_series(
        payload.get("electricity_price_eur_per_kwh"),
        "electricity_price_eur_per_kwh",
        horizon_steps,
        default_import,
    )
    export_prices = _resolve_series(
        payload.get("export_price_eur_per_kwh"),
        "export_price_eur_per_kwh",
        horizon_steps,
        default_export,
    )
    grid_co2_series = _resolve_series(
        payload.get("grid_co2_kg_per_kwh"),
        "grid_co2_kg_per_kwh",
        horizon_steps,
        default_grid_co2,
        min_value=0.0,
    )

    allow_grid_export = _require_bool(
        payload.get("allow_grid_export", True), "allow_grid_export"
    )
    export_limit_raw = payload.get("export_limit_kw")
    export_limit_kw = (
        substation_limit_kw
        if export_limit_raw is None
        else _require_float(export_limit_raw, "export_limit_kw", min_value=0.0)
    )
    demand_charge_eur_per_kw = _require_float(
        payload.get("demand_charge_eur_per_kw", _DEFAULT_DEMAND_CHARGE_EUR_PER_KW),
        "demand_charge_eur_per_kw",
        min_value=0.0,
    )
    diesel_price_eur_per_l = _require_float(
        payload.get("diesel_price_eur_per_l", _DEFAULT_DIESEL_PRICE_EUR_PER_L),
        "diesel_price_eur_per_l",
        min_value=0.0,
    )
    carbon_price_eur_per_tonne = _require_float(
        payload.get("carbon_price_eur_per_tonne", _DEFAULT_CARBON_PRICE_EUR_PER_TONNE),
        "carbon_price_eur_per_tonne",
        min_value=0.0,
    )
    fueleu_penalty_rate = _require_float(
        payload.get("fueleu_penalty_eur_per_kwh", _DEFAULT_FUELEU_PENALTY_EUR_PER_KWH),
        "fueleu_penalty_eur_per_kwh",
        min_value=0.0,
    )
    fueleu_min_gt = _require_float(
        payload.get("fueleu_min_gross_tonnage", _DEFAULT_FUELEU_MIN_GROSS_TONNAGE),
        "fueleu_min_gross_tonnage",
        strictly_greater_than=0.0,
    )
    fueleu_min_stay_hours = _require_float(
        payload.get("fueleu_min_stay_hours", _DEFAULT_FUELEU_MIN_STAY_HOURS),
        "fueleu_min_stay_hours",
        min_value=0.0,
    )
    round_up_non_compliant_hours = _require_bool(
        payload.get("round_up_non_compliant_hours", False),
        "round_up_non_compliant_hours",
    )
    include_timeseries = _require_bool(
        payload.get("include_timeseries", True), "include_timeseries"
    )
    diesel_factors = _parse_diesel_factors(payload)

    # Pre-compute call static metadata and event lists for O(T * B) sweep
    n_calls = len(calls)
    call_in_scope: list[bool] = [False] * n_calls
    call_sfc_engaged: list[bool] = [False] * n_calls
    call_eta_total: list[float] = [0.0] * n_calls
    call_berths: list[_BerthSpec] = []

    arrivals_at: list[list[int]] = [[] for _ in range(horizon_steps)]
    departures_at: list[list[int]] = [[] for _ in range(horizon_steps + 1)]

    for idx, call in enumerate(calls):
        berth = berths[call.berth_id]
        call_berths.append(berth)
        stay_hours = (call.departure_step - call.arrival_step) * step_hours
        call_in_scope[idx] = (
            call.vessel_type in FUELEU_IN_SCOPE_VESSEL_TYPES
            and call.gross_tonnage >= fueleu_min_gt
            and stay_hours + _EPS >= fueleu_min_stay_hours
        )
        if berth.ops_type != "none":
            sfc_on = call.vessel_frequency_hz != berth.grid_frequency_hz
            call_sfc_engaged[idx] = sfc_on
            call_eta_total[idx] = (
                berth.transformer_efficiency * berth.sfc_efficiency
                if sfc_on
                else berth.transformer_efficiency
            )
        arrivals_at[call.arrival_step].append(idx)
        departures_at[call.departure_step].append(idx)

    effective_charge_price_threshold: float = (
        bess.charge_price_threshold_eur_per_kwh
        if bess.charge_price_threshold_eur_per_kwh is not None
        else _median(import_prices)
    )
    charge_price_limit = effective_charge_price_threshold + _EPS

    # Pre-pass to derive automatic peak-shave target if BESS active and target unset
    effective_peak_target_kw: float | None = None
    if bess.active:
        if bess.peak_shave_target_kw is not None:
            effective_peak_target_kw = min(
                bess.peak_shave_target_kw, substation_limit_kw
            )
        else:
            ops_desired_grid_kw: list[float] = [0.0] * horizon_steps
            active_pre: set[int] = set()
            for t in range(horizon_steps):
                for c_idx in departures_at[t]:
                    active_pre.discard(c_idx)
                for c_idx in arrivals_at[t]:
                    active_pre.add(c_idx)
                step_desired_list: list[float] = []
                for c_idx in active_pre:
                    call = calls[c_idx]
                    berth = call_berths[c_idx]
                    if (
                        berth.ops_type == "none"
                        or not call.ops_ready
                        or t < call.arrival_step + call.connect_steps
                        or t >= call.departure_step - call.disconnect_steps
                    ):
                        continue
                    capable = min(call.berth_load_kw, berth.max_power_kw)
                    if capable > _EPS:
                        step_desired_list.append(
                            capable / call_eta_total[c_idx] + berth.standby_loss_kw
                        )
                ops_desired_grid_kw[t] = math.fsum(step_desired_list)
            effective_peak_target_kw = _derive_peak_shave_target_kw(
                ops_desired_grid_kw,
                pv_series,
                import_prices,
                charge_price_limit,
                bess,
                substation_limit_kw,
                step_hours,
            )

    # Per-call accumulators
    call_acc: list[_CallAccumulator] = [
        _CallAccumulator(
            ops_delivered_steps=[],
            ops_grid_draw_steps=[],
            ops_conv_loss_steps=[],
            ops_standby_loss_steps=[],
            aux_diesel_steps=[],
            compliant_hour_steps=[],
            non_compliant_hour_steps=[],
            allowed_transition_hour_steps=[],
            unmet_reasons=set(),
        )
        for _ in range(n_calls)
    ]

    # Per-step series
    ts_ops_delivered_kw: list[float] = [0.0] * horizon_steps
    ts_ops_grid_draw_kw: list[float] = [0.0] * horizon_steps
    ts_ops_conv_loss_kw: list[float] = [0.0] * horizon_steps
    ts_ops_standby_loss_kw: list[float] = [0.0] * horizon_steps
    ts_aux_diesel_kw: list[float] = [0.0] * horizon_steps
    ts_pv_curtailed_kw: list[float] = [0.0] * horizon_steps
    ts_bess_charge_kw: list[float] = [0.0] * horizon_steps
    ts_bess_discharge_kw: list[float] = [0.0] * horizon_steps
    ts_bess_soc: list[float] = [bess.soc_init] * horizon_steps
    ts_grid_import_kw: list[float] = [0.0] * horizon_steps
    ts_grid_export_kw: list[float] = [0.0] * horizon_steps
    ts_active_berths: list[int] = [0] * horizon_steps

    # Unmet breakdown accumulators (per-step kW lists)
    unmet_berth_cap_kw_steps: list[float] = [0.0] * horizon_steps
    unmet_feeder_limit_kw_steps: list[float] = [0.0] * horizon_steps
    unmet_transition_kw_steps: list[float] = [0.0] * horizon_steps
    unmet_not_ready_kw_steps: list[float] = [0.0] * horizon_steps
    unmet_no_ops_berth_kw_steps: list[float] = [0.0] * horizon_steps

    # BESS compensated energy state & hoisted loop-invariant parameters
    bess_active = bess.active
    bess_cap = bess.capacity_kwh
    bess_max_ch = bess.max_charge_kw
    bess_max_dis = bess.max_discharge_kw
    bess_eta_ch = bess.eta_charge
    bess_eta_dis = bess.eta_discharge
    bess_dis_price_thr = bess.discharge_price_threshold_eur_per_kwh
    e_init = bess.soc_init * bess_cap
    e_min = bess.soc_min * bess_cap
    e_max = bess.soc_max * bess_cap
    e_delta_sum = 0.0
    e_delta_comp = 0.0
    bess_delta_e_steps: list[float] = [0.0] * horizon_steps

    charge_ceiling_kw = (
        min(substation_limit_kw, effective_peak_target_kw)
        if effective_peak_target_kw is not None
        else 0.0
    )
    peak_target = (
        effective_peak_target_kw
        if effective_peak_target_kw is not None
        else substation_limit_kw
    )
    export_cap = export_limit_kw if allow_grid_export else 0.0

    max_power_balance_residual_kw = 0.0
    peak_unshaved_ops_grid_demand_kw = 0.0
    active_calls: set[int] = set()

    for t in range(horizon_steps):
        if departures_at[t]:
            for c_idx in departures_at[t]:
                active_calls.discard(c_idx)
        if arrivals_at[t]:
            for c_idx in arrivals_at[t]:
                active_calls.add(c_idx)

        n_active = len(active_calls)
        ts_active_berths[t] = n_active
        pv_kw = pv_series[t]
        import_price = import_prices[t]

        if bess_active:
            bess_max_dis_now = _safe_max_discharge_kw(
                e_init,
                e_delta_sum,
                e_delta_comp,
                e_min,
                bess_max_dis,
                bess_eta_dis,
                step_hours,
            )
            bess_max_ch_now = _safe_max_charge_kw(
                e_init,
                e_delta_sum,
                e_delta_comp,
                e_max,
                bess_max_ch,
                bess_eta_ch,
                step_hours,
            )
        else:
            bess_max_dis_now = 0.0
            bess_max_ch_now = 0.0

        if n_active == 0:
            ops_grid_draw_kw = 0.0
        else:
            # Classify active calls at step t
            eligible_in_scope: list[tuple[int, float, float, float, float]] = []
            eligible_exempt: list[tuple[int, float, float, float, float]] = []
            eligible_capable_map: dict[int, float] = {}

            step_unmet_no_ops = 0.0
            step_unmet_not_ready = 0.0
            step_unmet_transition = 0.0
            step_unmet_berth_cap = 0.0
            step_unmet_feeder = 0.0
            step_aux_list: list[float] = []

            for c_idx in sorted(active_calls):
                call = calls[c_idx]
                berth = call_berths[c_idx]
                acc = call_acc[c_idx]
                load_kw = call.berth_load_kw

                if berth.ops_type == "none":
                    acc.aux_diesel_steps.append(load_kw)
                    acc.ops_delivered_steps.append(0.0)
                    acc.ops_grid_draw_steps.append(0.0)
                    acc.ops_conv_loss_steps.append(0.0)
                    acc.ops_standby_loss_steps.append(0.0)
                    if load_kw > _EPS:
                        acc.unmet_reasons.add("berth_no_ops")
                        step_unmet_no_ops += load_kw
                        step_aux_list.append(load_kw)
                    continue

                if not call.ops_ready:
                    acc.aux_diesel_steps.append(load_kw)
                    acc.ops_delivered_steps.append(0.0)
                    acc.ops_grid_draw_steps.append(0.0)
                    acc.ops_conv_loss_steps.append(0.0)
                    acc.ops_standby_loss_steps.append(0.0)
                    if load_kw > _EPS:
                        acc.unmet_reasons.add("vessel_not_ops_ready")
                        step_unmet_not_ready += load_kw
                        step_aux_list.append(load_kw)
                    continue

                in_connect = t < call.arrival_step + call.connect_steps
                in_disconnect = t >= call.departure_step - call.disconnect_steps
                if in_connect or in_disconnect:
                    acc.aux_diesel_steps.append(load_kw)
                    acc.ops_delivered_steps.append(0.0)
                    acc.ops_grid_draw_steps.append(0.0)
                    acc.ops_conv_loss_steps.append(0.0)
                    acc.ops_standby_loss_steps.append(0.0)
                    acc.allowed_transition_hour_steps.append(step_hours)
                    if load_kw > _EPS:
                        acc.unmet_reasons.add(
                            "connection_transition"
                            if in_connect
                            else "disconnection_transition"
                        )
                        step_unmet_transition += load_kw
                        step_aux_list.append(load_kw)
                    continue

                # OPS-eligible hoteling step
                capable_ops_kw = min(load_kw, berth.max_power_kw)
                berth_cap_shortfall = max(0.0, load_kw - capable_ops_kw)
                if berth_cap_shortfall > _EPS:
                    acc.unmet_reasons.add("berth_capacity_limit")
                    step_unmet_berth_cap += berth_cap_shortfall

                eta_total = call_eta_total[c_idx]
                if capable_ops_kw > _EPS:
                    desired_grid_kw = capable_ops_kw / eta_total + berth.standby_loss_kw
                else:
                    desired_grid_kw = 0.0

                eligible_capable_map[c_idx] = capable_ops_kw
                entry = (
                    c_idx,
                    desired_grid_kw,
                    capable_ops_kw,
                    eta_total,
                    berth.standby_loss_kw,
                )
                if call_in_scope[c_idx]:
                    eligible_in_scope.append(entry)
                else:
                    eligible_exempt.append(entry)

            # Allocate terminal feeder + PV + BESS discharge budget across OPS-eligible calls
            all_allocs: dict[int, tuple[float, float]] = {}
            if eligible_capable_map:
                max_supply_kw = substation_limit_kw + pv_kw + bess_max_dis_now
                rem_budget = max_supply_kw
                if eligible_in_scope:
                    alloc_t1, rem_budget = _allocate_feeder_tier(
                        eligible_in_scope, rem_budget
                    )
                    all_allocs.update(alloc_t1)
                if eligible_exempt:
                    alloc_t2, _ = _allocate_feeder_tier(eligible_exempt, rem_budget)
                    all_allocs.update(alloc_t2)

            step_ops_del_list: list[float] = []
            step_ops_grid_list: list[float] = []
            step_ops_conv_list: list[float] = []
            step_ops_standby_list: list[float] = []

            for c_idx, capable_ops_kw in eligible_capable_map.items():
                call = calls[c_idx]
                berth = call_berths[c_idx]
                acc = call_acc[c_idx]
                eta_total = call_eta_total[c_idx]
                load_kw = call.berth_load_kw

                delivered_kw, grid_draw_kw = all_allocs.get(c_idx, (0.0, 0.0))
                if delivered_kw <= _EPS:
                    delivered_kw = 0.0
                    grid_draw_kw = 0.0
                    conv_loss_kw = 0.0
                    standby_applied_kw = 0.0
                else:
                    conv_loss_kw = max(0.0, delivered_kw / eta_total - delivered_kw)
                    standby_applied_kw = berth.standby_loss_kw
                    if call_sfc_engaged[c_idx]:
                        acc.sfc_engaged_steps += 1

                feeder_shortfall = max(0.0, capable_ops_kw - delivered_kw)
                if feeder_shortfall > _EPS:
                    acc.unmet_reasons.add("substation_feeder_limit")
                    step_unmet_feeder += feeder_shortfall

                aux_kw = max(0.0, load_kw - delivered_kw)
                acc.ops_delivered_steps.append(delivered_kw)
                acc.ops_grid_draw_steps.append(grid_draw_kw)
                acc.ops_conv_loss_steps.append(conv_loss_kw)
                acc.ops_standby_loss_steps.append(standby_applied_kw)
                acc.aux_diesel_steps.append(aux_kw)

                if load_kw <= _EPS:
                    acc.compliant_hour_steps.append(step_hours)
                else:
                    frac = min(1.0, max(0.0, delivered_kw / load_kw))
                    if abs(1.0 - frac) <= _EPS * max(1.0, load_kw):
                        frac = 1.0
                    elif frac <= _EPS:
                        frac = 0.0
                    acc.compliant_hour_steps.append(step_hours * frac)
                    acc.non_compliant_hour_steps.append(step_hours * (1.0 - frac))

                step_ops_del_list.append(delivered_kw)
                step_ops_grid_list.append(grid_draw_kw)
                step_ops_conv_list.append(conv_loss_kw)
                step_ops_standby_list.append(standby_applied_kw)
                if aux_kw > _EPS:
                    step_aux_list.append(aux_kw)

            ops_delivered_kw = math.fsum(step_ops_del_list)
            ops_grid_draw_kw = math.fsum(step_ops_grid_list)
            ops_conv_loss_kw = math.fsum(step_ops_conv_list)
            ops_standby_loss_kw = math.fsum(step_ops_standby_list)
            aux_diesel_kw = math.fsum(step_aux_list)

            ts_ops_delivered_kw[t] = ops_delivered_kw
            ts_ops_grid_draw_kw[t] = ops_grid_draw_kw
            ts_ops_conv_loss_kw[t] = ops_conv_loss_kw
            ts_ops_standby_loss_kw[t] = ops_standby_loss_kw
            ts_aux_diesel_kw[t] = aux_diesel_kw
            unmet_no_ops_berth_kw_steps[t] = step_unmet_no_ops
            unmet_not_ready_kw_steps[t] = step_unmet_not_ready
            unmet_transition_kw_steps[t] = step_unmet_transition
            unmet_berth_cap_kw_steps[t] = step_unmet_berth_cap
            unmet_feeder_limit_kw_steps[t] = step_unmet_feeder

        net_load_kw = ops_grid_draw_kw - pv_kw
        if net_load_kw > peak_unshaved_ops_grid_demand_kw:
            peak_unshaved_ops_grid_demand_kw = net_load_kw

        # Step 2: Shore-side BESS peak shaving, feeder support, and recharging
        bess_charge_kw = 0.0
        bess_discharge_kw = 0.0
        allow_grid_charge = import_price <= charge_price_limit

        if net_load_kw > _EPS:
            if bess_active and bess_max_dis_now > _EPS:
                feeder_need_kw = max(0.0, net_load_kw - substation_limit_kw)
                peak_need_kw = max(0.0, net_load_kw - peak_target)
                price_need_kw = (
                    net_load_kw
                    if (
                        bess_dis_price_thr is not None
                        and import_price >= bess_dis_price_thr - _EPS
                    )
                    else 0.0
                )
                desired_dis_kw = min(
                    net_load_kw, max(feeder_need_kw, peak_need_kw, price_need_kw)
                )
                bess_discharge_kw = _snap_zero(min(desired_dis_kw, bess_max_dis_now))

            if (
                bess_active
                and bess_discharge_kw == 0.0
                and bess_max_ch_now > _EPS
                and allow_grid_charge
                and net_load_kw < charge_ceiling_kw - _EPS
            ):
                headroom_kw = charge_ceiling_kw - net_load_kw
                bess_charge_kw = _snap_zero(min(headroom_kw, bess_max_ch_now))

            grid_import_kw = _snap_zero(
                max(0.0, net_load_kw + bess_charge_kw - bess_discharge_kw)
            )
            grid_export_kw = 0.0
            pv_curtailed_kw = 0.0
        else:
            pv_surplus_kw = max(0.0, pv_kw - ops_grid_draw_kw)
            bess_charge_from_pv_kw = 0.0
            bess_charge_from_grid_kw = 0.0

            if bess_active and bess_max_ch_now > _EPS:
                bess_charge_from_pv_kw = _snap_zero(min(pv_surplus_kw, bess_max_ch_now))
                rem_pv_surplus = max(0.0, pv_surplus_kw - bess_charge_from_pv_kw)
                rem_ch_cap = max(0.0, bess_max_ch_now - bess_charge_from_pv_kw)
                if (
                    rem_pv_surplus <= _EPS
                    and rem_ch_cap > _EPS
                    and allow_grid_charge
                    and charge_ceiling_kw > _EPS
                ):
                    bess_charge_from_grid_kw = _snap_zero(
                        min(charge_ceiling_kw, rem_ch_cap)
                    )
            else:
                rem_pv_surplus = pv_surplus_kw

            bess_charge_kw = _snap_zero(
                bess_charge_from_pv_kw + bess_charge_from_grid_kw
            )

            if rem_pv_surplus > _EPS:
                grid_export_kw = _snap_zero(min(rem_pv_surplus, export_cap))
                pv_curtailed_kw = _snap_zero(max(0.0, rem_pv_surplus - grid_export_kw))
                grid_import_kw = 0.0
            else:
                grid_export_kw = 0.0
                pv_curtailed_kw = 0.0
                grid_import_kw = _snap_zero(
                    max(0.0, ops_grid_draw_kw + bess_charge_kw - pv_kw)
                )

        # Finalize BESS state with strict SoC bounds and compensated accumulation
        if bess_active:
            if bess_charge_kw > 0.0:
                delta_e = bess_charge_kw * bess_eta_ch * step_hours
                e_delta_sum, e_delta_comp = _neumaier_add(
                    e_delta_sum, e_delta_comp, delta_e
                )
                bess_delta_e_steps[t] = delta_e
            elif bess_discharge_kw > 0.0:
                delta_e = -(bess_discharge_kw / bess_eta_dis) * step_hours
                e_delta_sum, e_delta_comp = _neumaier_add(
                    e_delta_sum, e_delta_comp, delta_e
                )
                bess_delta_e_steps[t] = delta_e
            else:
                bess_delta_e_steps[t] = 0.0

            ts_bess_soc[t] = (e_init + e_delta_sum + e_delta_comp) / bess_cap
        else:
            ts_bess_soc[t] = bess.soc_init

        ts_bess_charge_kw[t] = bess_charge_kw
        ts_bess_discharge_kw[t] = bess_discharge_kw
        ts_grid_import_kw[t] = grid_import_kw
        ts_grid_export_kw[t] = grid_export_kw
        ts_pv_curtailed_kw[t] = pv_curtailed_kw

        # Exact per-step electrical balance check
        lhs = grid_import_kw - grid_export_kw + pv_kw + bess_discharge_kw
        rhs = ops_grid_draw_kw + bess_charge_kw + pv_curtailed_kw
        step_residual = abs(lhs - rhs)
        if step_residual > max_power_balance_residual_kw:
            max_power_balance_residual_kw = step_residual

    # -----------------------------------------------------------------------
    # Horizon energy aggregation (strictly math.fsum)
    # -----------------------------------------------------------------------
    horizon_hours = horizon_steps * step_hours
    ops_delivered_kwh = math.fsum(ts_ops_delivered_kw) * step_hours
    ops_grid_draw_kwh = math.fsum(ts_ops_grid_draw_kw) * step_hours
    ops_conv_losses_kwh = math.fsum(ts_ops_conv_loss_kw) * step_hours
    ops_standby_losses_kwh = math.fsum(ts_ops_standby_loss_kw) * step_hours
    aux_diesel_kwh = math.fsum(ts_aux_diesel_kw) * step_hours
    total_vessel_demand_kwh = ops_delivered_kwh + aux_diesel_kwh

    unmet_berth_cap_kwh = math.fsum(unmet_berth_cap_kw_steps) * step_hours
    unmet_feeder_limit_kwh = math.fsum(unmet_feeder_limit_kw_steps) * step_hours
    unmet_transition_kwh = math.fsum(unmet_transition_kw_steps) * step_hours
    unmet_not_ready_kwh = math.fsum(unmet_not_ready_kw_steps) * step_hours
    unmet_no_ops_berth_kwh = math.fsum(unmet_no_ops_berth_kw_steps) * step_hours

    pv_generation_kwh = math.fsum(pv_series) * step_hours
    pv_curtailed_kwh = math.fsum(ts_pv_curtailed_kw) * step_hours
    grid_import_kwh = math.fsum(ts_grid_import_kw) * step_hours
    grid_export_kwh = math.fsum(ts_grid_export_kw) * step_hours

    bess_charge_kwh = math.fsum(ts_bess_charge_kw) * step_hours
    bess_discharge_kwh = math.fsum(ts_bess_discharge_kw) * step_hours
    bess_losses_kwh = (
        bess_charge_kwh * (1.0 - bess.eta_charge)
        + bess_discharge_kwh * (1.0 / bess.eta_discharge - 1.0)
        if bess.active
        else 0.0
    )

    bess_soc_end = ts_bess_soc[-1] if bess.active else bess.soc_init
    bess_soc_min_obs = (
        min(bess.soc_init, min(ts_bess_soc)) if bess.active else bess.soc_init
    )
    bess_soc_max_obs = (
        max(bess.soc_init, max(ts_bess_soc)) if bess.active else bess.soc_init
    )
    bess_efc = (
        bess_discharge_kwh / bess.capacity_kwh
        if (bess.active and bess.capacity_kwh > 0.0)
        else 0.0
    )
    bess_conservation_residual_kwh = (
        abs(
            (bess_soc_end * bess.capacity_kwh - bess.soc_init * bess.capacity_kwh)
            - math.fsum(bess_delta_e_steps)
        )
        if bess.active
        else 0.0
    )

    peak_grid_import_kw = max(ts_grid_import_kw, default=0.0)
    peak_demand_reduction_kw = max(
        0.0, peak_unshaved_ops_grid_demand_kw - peak_grid_import_kw
    )
    ops_coverage_ratio = (
        ops_delivered_kwh / total_vessel_demand_kwh
        if total_vessel_demand_kwh > _EPS
        else 0.0
    )

    # -----------------------------------------------------------------------
    # Per-call results & EU FuelEU Maritime compliance
    # -----------------------------------------------------------------------
    call_results: list[dict[str, Any]] = []
    berth_call_counts: dict[str, int] = {bid: 0 for bid in berths}
    berth_occ_hours: dict[str, list[float]] = {bid: [] for bid in berths}
    berth_ops_del_kwh: dict[str, list[float]] = {bid: [] for bid in berths}
    berth_ops_grid_kwh: dict[str, list[float]] = {bid: [] for bid in berths}
    berth_aux_kwh: dict[str, list[float]] = {bid: [] for bid in berths}
    berth_sfc_hours: dict[str, list[float]] = {bid: [] for bid in berths}

    in_scope_berth_hours_list: list[float] = []
    in_scope_compliant_hours_list: list[float] = []
    in_scope_transition_hours_list: list[float] = []
    in_scope_non_compliant_hours_list: list[float] = []
    in_scope_ops_del_kwh_list: list[float] = []
    in_scope_demand_kwh_list: list[float] = []
    ops_fueleu_penalties: list[float] = []
    baseline_fueleu_penalties: list[float] = []
    in_scope_count = 0

    for idx, call in enumerate(calls):
        berth = call_berths[idx]
        acc = call_acc[idx]
        stay_hours = (call.departure_step - call.arrival_step) * step_hours
        c_ops_del_kwh = math.fsum(acc.ops_delivered_steps) * step_hours
        c_ops_grid_kwh = math.fsum(acc.ops_grid_draw_steps) * step_hours
        c_ops_conv_kwh = math.fsum(acc.ops_conv_loss_steps) * step_hours
        c_ops_standby_kwh = math.fsum(acc.ops_standby_loss_steps) * step_hours
        c_aux_kwh = math.fsum(acc.aux_diesel_steps) * step_hours
        c_total_kwh = c_ops_del_kwh + c_aux_kwh

        if c_total_kwh > _EPS:
            c_cov_ratio = c_ops_del_kwh / c_total_kwh
        else:
            c_cov_ratio = 1.0 if (call.ops_ready and berth.ops_type != "none") else 0.0

        # If a call never received any OPS (not ready, non-OPS berth, or 100% curtailed),
        # no OPS connection took place so entire stay is non-compliant (if load > 0).
        if c_ops_del_kwh <= _EPS and call.berth_load_kw > _EPS:
            raw_compliant_h = 0.0
            raw_transition_h = 0.0
            raw_non_compliant_h = stay_hours
        else:
            raw_compliant_h = math.fsum(acc.compliant_hour_steps)
            raw_transition_h = math.fsum(acc.allowed_transition_hour_steps)
            raw_non_compliant_h = math.fsum(acc.non_compliant_hour_steps)

        fueleu_eval = evaluate_fueleu_maritime_call(
            {
                "vessel_type": call.vessel_type,
                "gross_tonnage": call.gross_tonnage,
                "berth_duration_hours": stay_hours,
                "berth_load_kw": call.berth_load_kw,
                "compliant_hours": raw_compliant_h,
                "allowed_transition_hours": raw_transition_h,
                "non_compliant_hours": raw_non_compliant_h,
                "fueleu_penalty_eur_per_kwh": fueleu_penalty_rate,
                "fueleu_min_gross_tonnage": fueleu_min_gt,
                "fueleu_min_stay_hours": fueleu_min_stay_hours,
                "round_up_non_compliant_hours": round_up_non_compliant_hours,
            }
        )

        if fueleu_eval["fueleu_in_scope"]:
            in_scope_count += 1
            in_scope_berth_hours_list.append(stay_hours)
            in_scope_compliant_hours_list.append(fueleu_eval["compliant_hours"])
            in_scope_transition_hours_list.append(
                fueleu_eval["allowed_transition_hours"]
            )
            in_scope_non_compliant_hours_list.append(fueleu_eval["non_compliant_hours"])
            in_scope_ops_del_kwh_list.append(c_ops_del_kwh)
            in_scope_demand_kwh_list.append(c_total_kwh)
            ops_fueleu_penalties.append(fueleu_eval["fueleu_penalty_eur"])
            baseline_fueleu_penalties.append(fueleu_eval["baseline_fueleu_penalty_eur"])

        berth_call_counts[berth.berth_id] += 1
        berth_occ_hours[berth.berth_id].append(stay_hours)
        berth_ops_del_kwh[berth.berth_id].append(c_ops_del_kwh)
        berth_ops_grid_kwh[berth.berth_id].append(c_ops_grid_kwh)
        berth_aux_kwh[berth.berth_id].append(c_aux_kwh)
        berth_sfc_hours[berth.berth_id].append(acc.sfc_engaged_steps * step_hours)

        call_results.append(
            {
                "call_id": call.call_id,
                "berth_id": call.berth_id,
                "vessel_type": call.vessel_type,
                "gross_tonnage": call.gross_tonnage,
                "arrival_step": call.arrival_step,
                "departure_step": call.departure_step,
                "berth_duration_hours": stay_hours,
                "berth_load_kw": call.berth_load_kw,
                "vessel_frequency_hz": call.vessel_frequency_hz,
                "berth_grid_frequency_hz": berth.grid_frequency_hz,
                "ops_ready": call.ops_ready,
                "ops_type": berth.ops_type,
                "sfc_engaged": call_sfc_engaged[idx] and (c_ops_del_kwh > _EPS),
                "conversion_efficiency": call_eta_total[idx],
                "total_demand_kwh": c_total_kwh,
                "ops_delivered_kwh": c_ops_del_kwh,
                "ops_grid_draw_kwh": c_ops_grid_kwh,
                "ops_conversion_losses_kwh": c_ops_conv_kwh,
                "ops_standby_losses_kwh": c_ops_standby_kwh,
                "aux_diesel_kwh": c_aux_kwh,
                "ops_coverage_ratio": c_cov_ratio,
                "unmet_reasons": sorted(acc.unmet_reasons),
                "fueleu_in_scope": fueleu_eval["fueleu_in_scope"],
                "fueleu_exemption_reasons": fueleu_eval["exemption_reasons"],
                "fueleu_compliant_hours": fueleu_eval["compliant_hours"],
                "fueleu_allowed_transition_hours": fueleu_eval[
                    "allowed_transition_hours"
                ],
                "fueleu_non_compliant_hours": fueleu_eval["non_compliant_hours"],
                "fueleu_penalty_eur": fueleu_eval["fueleu_penalty_eur"],
                "baseline_fueleu_penalty_eur": fueleu_eval[
                    "baseline_fueleu_penalty_eur"
                ],
            }
        )

    in_scope_demand_kwh = math.fsum(in_scope_demand_kwh_list)
    in_scope_ops_del_kwh = math.fsum(in_scope_ops_del_kwh_list)
    ops_fueleu_penalty_total = math.fsum(ops_fueleu_penalties)
    baseline_fueleu_penalty_total = math.fsum(baseline_fueleu_penalties)

    fueleu_summary: dict[str, Any] = {
        "total_calls": n_calls,
        "in_scope_calls": in_scope_count,
        "exempt_calls": n_calls - in_scope_count,
        "in_scope_berth_hours": math.fsum(in_scope_berth_hours_list),
        "in_scope_compliant_hours": math.fsum(in_scope_compliant_hours_list),
        "in_scope_allowed_transition_hours": math.fsum(in_scope_transition_hours_list),
        "in_scope_non_compliant_hours": math.fsum(in_scope_non_compliant_hours_list),
        "in_scope_ops_coverage_ratio": (
            in_scope_ops_del_kwh / in_scope_demand_kwh
            if in_scope_demand_kwh > _EPS
            else 0.0
        ),
        "ops_scenario_penalty_eur": ops_fueleu_penalty_total,
        "baseline_penalty_eur": baseline_fueleu_penalty_total,
        "avoided_penalty_eur": baseline_fueleu_penalty_total - ops_fueleu_penalty_total,
        "fueleu_penalty_eur_per_kwh": fueleu_penalty_rate,
    }

    berth_summaries: list[dict[str, Any]] = []
    for bid, berth in berths.items():
        occ_h = math.fsum(berth_occ_hours[bid])
        berth_summaries.append(
            {
                "berth_id": bid,
                "ops_type": berth.ops_type,
                "max_power_kw": berth.max_power_kw,
                "grid_frequency_hz": berth.grid_frequency_hz,
                "call_count": berth_call_counts[bid],
                "occupied_hours": occ_h,
                "utilization_ratio": occ_h / horizon_hours,
                "ops_delivered_kwh": math.fsum(berth_ops_del_kwh[bid]),
                "ops_grid_draw_kwh": math.fsum(berth_ops_grid_kwh[bid]),
                "aux_diesel_kwh": math.fsum(berth_aux_kwh[bid]),
                "sfc_engaged_hours": math.fsum(berth_sfc_hours[bid]),
            }
        )

    # -----------------------------------------------------------------------
    # Emissions avoidance (baseline 100% aux diesel vs OPS + grid)
    # -----------------------------------------------------------------------
    baseline_diesel = _compute_diesel_metrics(total_vessel_demand_kwh, diesel_factors)
    ops_diesel = _compute_diesel_metrics(aux_diesel_kwh, diesel_factors)
    ops_grid_co2_kg = (
        math.fsum(
            ts_grid_import_kw[t] * grid_co2_series[t] for t in range(horizon_steps)
        )
        * step_hours
    )
    ops_total_co2_kg = ops_diesel["co2_kg"] + ops_grid_co2_kg

    emissions_summary: dict[str, float] = {
        "baseline_diesel_fuel_kg": baseline_diesel["fuel_kg"],
        "baseline_diesel_fuel_l": baseline_diesel["fuel_l"],
        "baseline_diesel_thermal_mwh": baseline_diesel["fuel_thermal_mwh"],
        "ops_diesel_fuel_kg": ops_diesel["fuel_kg"],
        "ops_diesel_fuel_l": ops_diesel["fuel_l"],
        "ops_diesel_thermal_mwh": ops_diesel["fuel_thermal_mwh"],
        "avoided_diesel_fuel_kg": baseline_diesel["fuel_kg"] - ops_diesel["fuel_kg"],
        "avoided_diesel_fuel_l": baseline_diesel["fuel_l"] - ops_diesel["fuel_l"],
        "avoided_diesel_thermal_mwh": (
            baseline_diesel["fuel_thermal_mwh"] - ops_diesel["fuel_thermal_mwh"]
        ),
        "baseline_co2_kg": baseline_diesel["co2_kg"],
        "ops_diesel_co2_kg": ops_diesel["co2_kg"],
        "ops_grid_co2_kg": ops_grid_co2_kg,
        "ops_total_co2_kg": ops_total_co2_kg,
        "net_co2_avoided_kg": baseline_diesel["co2_kg"] - ops_total_co2_kg,
        "baseline_nox_kg": baseline_diesel["nox_kg"],
        "ops_nox_kg": ops_diesel["nox_kg"],
        "avoided_nox_kg": baseline_diesel["nox_kg"] - ops_diesel["nox_kg"],
        "baseline_sox_kg": baseline_diesel["sox_kg"],
        "ops_sox_kg": ops_diesel["sox_kg"],
        "avoided_sox_kg": baseline_diesel["sox_kg"] - ops_diesel["sox_kg"],
        "baseline_pm25_kg": baseline_diesel["pm25_kg"],
        "ops_pm25_kg": ops_diesel["pm25_kg"],
        "avoided_pm25_kg": baseline_diesel["pm25_kg"] - ops_diesel["pm25_kg"],
    }

    # -----------------------------------------------------------------------
    # Baseline-delta financials
    # -----------------------------------------------------------------------
    baseline_diesel_fuel_cost_eur = baseline_diesel["fuel_l"] * diesel_price_eur_per_l
    baseline_carbon_cost_eur = (
        baseline_diesel["co2_kg"] / 1000.0
    ) * carbon_price_eur_per_tonne
    baseline_total_cost_eur = (
        baseline_diesel_fuel_cost_eur
        + baseline_carbon_cost_eur
        + baseline_fueleu_penalty_total
    )

    ops_electricity_energy_cost_eur = (
        math.fsum(
            ts_grid_import_kw[t] * import_prices[t]
            - ts_grid_export_kw[t] * export_prices[t]
            for t in range(horizon_steps)
        )
        * step_hours
    )
    ops_demand_charge_eur = peak_grid_import_kw * demand_charge_eur_per_kw
    ops_diesel_fuel_cost_eur = ops_diesel["fuel_l"] * diesel_price_eur_per_l
    ops_carbon_cost_eur = (ops_diesel["co2_kg"] / 1000.0) * carbon_price_eur_per_tonne
    ops_total_cost_eur = (
        ops_electricity_energy_cost_eur
        + ops_demand_charge_eur
        + ops_diesel_fuel_cost_eur
        + ops_carbon_cost_eur
        + ops_fueleu_penalty_total
    )

    total_cost_savings_eur = baseline_total_cost_eur - ops_total_cost_eur
    annualized_savings_eur = total_cost_savings_eur * (hours_per_year / horizon_hours)
    peak_demand_charge_savings_eur = peak_demand_reduction_kw * demand_charge_eur_per_kw

    financials_summary: dict[str, float] = {
        "baseline_diesel_fuel_cost_eur": baseline_diesel_fuel_cost_eur,
        "baseline_carbon_cost_eur": baseline_carbon_cost_eur,
        "baseline_fueleu_penalty_eur": baseline_fueleu_penalty_total,
        "baseline_total_cost_eur": baseline_total_cost_eur,
        "ops_electricity_energy_cost_eur": ops_electricity_energy_cost_eur,
        "ops_demand_charge_eur": ops_demand_charge_eur,
        "ops_diesel_fuel_cost_eur": ops_diesel_fuel_cost_eur,
        "ops_carbon_cost_eur": ops_carbon_cost_eur,
        "ops_fueleu_penalty_eur": ops_fueleu_penalty_total,
        "ops_total_cost_eur": ops_total_cost_eur,
        "total_cost_savings_eur": total_cost_savings_eur,
        "annualized_savings_eur": annualized_savings_eur,
        "peak_demand_charge_savings_vs_unshaved_eur": peak_demand_charge_savings_eur,
    }

    result: dict[str, Any] = {
        "horizon_steps": horizon_steps,
        "step_hours": step_hours,
        "horizon_hours": horizon_hours,
        "substation_limit_kw": substation_limit_kw,
        "effective_peak_shave_target_kw": effective_peak_target_kw,
        "energy_summary": {
            "total_vessel_demand_kwh": total_vessel_demand_kwh,
            "ops_delivered_kwh": ops_delivered_kwh,
            "ops_grid_draw_kwh": ops_grid_draw_kwh,
            "ops_conversion_losses_kwh": ops_conv_losses_kwh,
            "ops_standby_losses_kwh": ops_standby_losses_kwh,
            "aux_diesel_kwh": aux_diesel_kwh,
            "ops_unmet_berth_cap_kwh": unmet_berth_cap_kwh,
            "ops_unmet_feeder_limit_kwh": unmet_feeder_limit_kwh,
            "ops_unmet_transition_kwh": unmet_transition_kwh,
            "ops_unmet_not_ready_kwh": unmet_not_ready_kwh,
            "ops_unmet_no_ops_berth_kwh": unmet_no_ops_berth_kwh,
            "ops_coverage_ratio": ops_coverage_ratio,
            "pv_generation_kwh": pv_generation_kwh,
            "pv_curtailed_kwh": pv_curtailed_kwh,
            "grid_import_kwh": grid_import_kwh,
            "grid_export_kwh": grid_export_kwh,
            "bess_charge_kwh": bess_charge_kwh,
            "bess_discharge_kwh": bess_discharge_kwh,
            "bess_losses_kwh": bess_losses_kwh,
            "bess_soc_init": bess.soc_init,
            "bess_soc_end": bess_soc_end,
            "bess_soc_min_observed": bess_soc_min_obs,
            "bess_soc_max_observed": bess_soc_max_obs,
            "bess_equivalent_full_cycles": bess_efc,
            "peak_grid_import_kw": peak_grid_import_kw,
            "peak_unshaved_ops_grid_demand_kw": peak_unshaved_ops_grid_demand_kw,
            "peak_demand_reduction_kw": peak_demand_reduction_kw,
            "max_power_balance_residual_kw": max_power_balance_residual_kw,
            "bess_energy_conservation_residual_kwh": bess_conservation_residual_kwh,
        },
        "fueleu_maritime": fueleu_summary,
        "emissions": emissions_summary,
        "financials": financials_summary,
        "berth_summaries": berth_summaries,
        "call_results": call_results,
    }

    if include_timeseries:
        result["timeseries"] = {
            "ops_delivered_kw": ts_ops_delivered_kw,
            "ops_grid_draw_kw": ts_ops_grid_draw_kw,
            "aux_diesel_kw": ts_aux_diesel_kw,
            "pv_kw": list(pv_series),
            "pv_curtailed_kw": ts_pv_curtailed_kw,
            "bess_charge_kw": ts_bess_charge_kw,
            "bess_discharge_kw": ts_bess_discharge_kw,
            "bess_soc": ts_bess_soc,
            "grid_import_kw": ts_grid_import_kw,
            "grid_export_kw": ts_grid_export_kw,
            "active_berths": ts_active_berths,
        }

    return result
