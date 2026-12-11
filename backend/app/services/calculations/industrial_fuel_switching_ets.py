"""Industrial hybrid fuel-switching and EU ETS / CBAM dispatch engine.

Pure calculation module (stdlib-only, dict in / dict out, zero DB/IO) for
co-optimizing industrial process-heat assets under EU ETS Phase 4 and EU CBAM
Regulation (EU) 2023/956 (2026-2034 free-allocation phase-out schedule).

Models:
- Natural gas boiler (Scope 1 direct fuel emissions)
- Electric boiler (behind-the-meter PV + grid electricity, Scope 2 emissions)
- High-Temperature Heat Pump (HT-HP, scalar or time-varying COP)
- Clean fuel burner (green H2 or biomethane, configurable residual EF)
- Optional industrial steam / thermal-oil TES with Newton-cooling standby loss
- Site electrical grid import limit and peak electrical demand charge
- Exact per-step Carbon Switching Price (EUR/tCO2), EU CBAM 2026-2034
  phase-in schedule, Specific Embedded Emissions (SEE), chargeable ETS/CBAM
  liability, and Marginal Abatement Cost Curve (MACC).
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level default constants & statutory EU CBAM (2023/956) schedule
# ---------------------------------------------------------------------------
_DEFAULT_ETA_GAS: float = 0.90
_DEFAULT_GAS_CO2_KG_PER_KWH_FUEL: float = 0.202  # IPCC / EU ETS natural gas
_DEFAULT_ETA_ELEC_BOILER: float = 0.99
_DEFAULT_COP_HTHP: float = 2.8
_DEFAULT_ETA_CLEAN_FUEL: float = 0.90
_DEFAULT_CLEAN_FUEL_CO2_KG_PER_KWH_FUEL: float = 0.0
_DEFAULT_CLEAN_FUEL_EUR_PER_KWH: float = 0.12
_DEFAULT_GRID_CO2_KG_PER_KWH: float = 0.250
_DEFAULT_TES_ETA_CHARGE: float = 0.98
_DEFAULT_TES_ETA_DISCHARGE: float = 0.98
_DEFAULT_TES_STANDBY_LOSS_PER_HOUR: float = 0.005
_DEFAULT_TES_SOC_MIN: float = 0.10
_DEFAULT_TES_SOC_MAX: float = 0.95
_DEFAULT_TES_SOC_INIT: float = 0.50

_MIN_VALID_YEAR: int = 1990
_MAX_VALID_YEAR: int = 2100

# Statutory EU CBAM phase-in / free-allocation phase-out schedule
# Regulation (EU) 2023/956 Article 31 & Directive 2003/87/EC Article 10a(1a).
CBAM_PHASE_IN_SCHEDULE: dict[int, float] = {
    2026: 0.025,
    2027: 0.05,
    2028: 0.10,
    2029: 0.225,
    2030: 0.485,
    2031: 0.61,
    2032: 0.735,
    2033: 0.86,
    2034: 1.0,
}

# Asset codes for fast 1D merit-order supply blocks.
_ASSET_GAS: int = 0
_ASSET_CF: int = 1
_ASSET_HP: int = 2
_ASSET_EB: int = 3


# ---------------------------------------------------------------------------
# Internal typed configuration & result dataclasses
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _GasBoilerConfig:
    max_th_kw: float
    eta_gas: float
    gas_co2_kg_per_kwh_fuel: float
    om_eur_per_kwh_th: float


@dataclass(frozen=True)
class _ElectricBoilerConfig:
    max_th_kw: float
    eta_elec_boiler: float
    om_eur_per_kwh_th: float


@dataclass(frozen=True)
class _HTHPConfig:
    max_th_kw: float
    cop_series: list[float]
    om_eur_per_kwh_th: float


@dataclass(frozen=True)
class _CleanFuelConfig:
    max_th_kw: float
    eta_clean_fuel: float
    clean_fuel_co2_kg_per_kwh_fuel: float
    price_series: list[float]
    om_eur_per_kwh_th: float
    fuel_name: str


@dataclass(frozen=True)
class _TESConfig:
    capacity_kwh_th: float
    max_charge_kw_th: float
    max_discharge_kw_th: float
    eta_charge: float
    eta_discharge: float
    standby_loss_per_hour: float
    soc_min: float
    soc_max: float
    soc_init: float

    @property
    def enabled(self) -> bool:
        return self.capacity_kwh_th > 0.0


@dataclass(frozen=True)
class _ETSCBAMConfig:
    year: int
    production_tonnes: float
    benchmark_tco2_per_tonne: float
    include_scope2_in_carbon_price: bool
    tradeable_free_allocation: bool
    cbam_phase_in_factor: float
    free_allocation_tco2: float


@dataclass(frozen=True)
class _ValidatedInputs:
    n_steps: int
    dt_hours: float
    heat_demand_kw_th: list[float]
    elec_price_eur_per_kwh: list[float]
    gas_price_eur_per_kwh: list[float]
    eua_price_eur_per_tco2: list[float]
    grid_co2_kg_per_kwh: list[float]
    pv_generation_kw: list[float]
    pv_export_price_eur_per_kwh: list[float]
    grid_import_limit_kw: float | None
    demand_charge_eur_per_kw: float
    gas_boiler: _GasBoilerConfig
    electric_boiler: _ElectricBoilerConfig
    hthp: _HTHPConfig
    clean_fuel: _CleanFuelConfig
    tes: _TESConfig
    ets_cbam: _ETSCBAMConfig
    include_timeseries: bool


@dataclass(frozen=True)
class _DispatchResult:
    strategy: str
    shadow_multiplier: float
    peak_grid_cap_kw: float | None
    gas_heat_kw: list[float]
    eb_heat_kw: list[float]
    hp_heat_kw: list[float]
    cf_heat_kw: list[float]
    unmet_heat_kw: list[float]
    tes_charge_kw: list[float]
    tes_discharge_kw: list[float]
    tes_energy_kwh: list[float]
    tes_soc: list[float]
    tes_standby_loss_kwh: list[float]
    eb_elec_kw: list[float]
    hp_elec_kw: list[float]
    total_elec_kw: list[float]
    grid_import_kw: list[float]
    pv_self_consumed_kw: list[float]
    pv_surplus_kw: list[float]
    gas_fuel_kwh: list[float]
    clean_fuel_kwh: list[float]
    scope1_kg: list[float]
    scope2_kg: list[float]
    # Aggregated costs & accounting
    fuel_cost_eur: float
    grid_import_cost_eur: float
    pv_export_revenue_eur: float
    elec_cost_eur: float
    om_cost_eur: float
    demand_charge_eur: float
    energy_om_cost_eur: float
    gross_carbon_cost_eur: float
    free_allocation_credit_eur: float
    net_carbon_cost_eur: float
    total_cost_eur: float
    scope1_tco2: float
    scope2_tco2: float
    total_emissions_tco2: float
    covered_emissions_tco2: float
    chargeable_emissions_tco2: float
    surplus_free_allowances_tco2: float
    peak_grid_import_kw: float
    unmet_heat_kwh: float
    # Per-step guidance for TES arbitrage
    step_cost_rate: list[float]
    mc_supply_th: list[float]
    mc_avoid_th: list[float]


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _tol(scale: float) -> float:
    """Magnitude-scaled floating-point tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


def _require_finite_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"'{name}' must be a finite number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"'{name}' must be finite, got {value!r}")
    return result


def _require_non_negative(value: object, name: str) -> float:
    val = _require_finite_float(value, name)
    if val < 0.0:
        raise ValueError(f"'{name}' must be >= 0, got {val}")
    return val


def _require_positive(value: object, name: str) -> float:
    val = _require_finite_float(value, name)
    if val <= 0.0:
        raise ValueError(f"'{name}' must be > 0, got {val}")
    return val


def _require_efficiency(value: object, name: str) -> float:
    val = _require_finite_float(value, name)
    if val <= 0.0 or val > 1.0:
        raise ValueError(f"'{name}' must be in (0, 1], got {val}")
    return val


def _require_cop(value: object, name: str) -> float:
    val = _require_finite_float(value, name)
    if val < 1.0:
        raise ValueError(f"'{name}' must be >= 1.0, got {val}")
    return val


def _require_bool(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be a bool, got {type(value).__name__}")
    return value


def _require_mapping(value: object, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"'{name}' must be a mapping, got {type(value).__name__}")
    return value


def _require_series(
    value: object,
    name: str,
    n_steps: int,
    *,
    allow_negative: bool = False,
    min_value: float | None = None,
) -> list[float]:
    """Validate a scalar or sequence of floats into a length-n_steps list."""
    if isinstance(value, bool):
        raise ValueError(f"'{name}' must be a numeric scalar or sequence, got bool")
    if isinstance(value, (int, float)):
        v = _require_finite_float(value, name)
        if not allow_negative and v < 0.0:
            raise ValueError(f"'{name}' must be >= 0, got {v}")
        if min_value is not None and v < min_value:
            raise ValueError(f"'{name}' must be >= {min_value}, got {v}")
        return [v] * n_steps
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(
            f"'{name}' must be a numeric scalar or sequence, got {type(value).__name__}"
        )
    if len(value) != n_steps:
        raise ValueError(
            f"'{name}' length ({len(value)}) must match n_steps ({n_steps})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        v = _require_finite_float(item, f"{name}[{idx}]")
        if not allow_negative and v < 0.0:
            raise ValueError(f"'{name}[{idx}]' must be >= 0, got {v}")
        if min_value is not None and v < min_value:
            raise ValueError(f"'{name}[{idx}]' must be >= {min_value}, got {v}")
        out.append(v)
    return out


# ---------------------------------------------------------------------------
# Public API 1: Statutory EU CBAM (2023/956) phase-in schedule
# ---------------------------------------------------------------------------
def cbam_phase_in_factor(year: int) -> float:
    """Return statutory EU CBAM (Regulation (EU) 2023/956) phase-in factor.

    Represents the fraction of EU ETS free allocation phased out (and CBAM
    obligation phased in) for the given compliance year:
    - ``<= 2025``: ``0.0`` (transitional period, 100% free allocation)
    - ``2026``: ``0.025``
    - ``2027``: ``0.05``
    - ``2028``: ``0.10``
    - ``2029``: ``0.225``
    - ``2030``: ``0.485``
    - ``2031``: ``0.61``
    - ``2032``: ``0.735``
    - ``2033``: ``0.86``
    - ``>= 2034``: ``1.0`` (full CBAM, 0% free allocation)

    Args:
        year: Compliance calendar year (integer in [1990, 2100]).

    Returns:
        Phase-in factor in ``[0.0, 1.0]``.
    """
    if isinstance(year, bool) or not isinstance(year, int):
        raise ValueError(f"'year' must be an integer, got {type(year).__name__}")
    if year < _MIN_VALID_YEAR or year > _MAX_VALID_YEAR:
        raise ValueError(
            f"'year' must be between {_MIN_VALID_YEAR} and {_MAX_VALID_YEAR}, got {year}"
        )
    if year <= 2025:
        return 0.0
    if year >= 2034:
        return 1.0
    return CBAM_PHASE_IN_SCHEDULE[year]


# ---------------------------------------------------------------------------
# Public API 2: Exact Carbon Switching Price (EUR/tCO2)
# ---------------------------------------------------------------------------
def _single_switching_price(
    mc_alt_ex_carbon: float,
    mc_gas_ex_carbon: float,
    ef_alt_kg_per_kwh_th: float,
    ef_gas_kg_per_kwh_th: float,
) -> float | None:
    """Exact carbon price (EUR/tCO2) at which alternative matches gas boiler."""
    delta_ef_kg = ef_gas_kg_per_kwh_th - ef_alt_kg_per_kwh_th
    if delta_ef_kg <= 1e-15:
        return None
    return (mc_alt_ex_carbon - mc_gas_ex_carbon) / (delta_ef_kg / 1000.0)


def compute_carbon_switching_price(params: Mapping[str, object]) -> dict[str, Any]:
    """Compute exact carbon switching prices (EUR/tCO2) relative to gas boiler.

    For each alternative technology (electric boiler, HT-HP, clean fuel burner)
    under both Scope-1-only (EU ETS direct) and Scope 1+2 (CBAM direct +
    indirect electricity), computes:

        CSP = (mc_alt_ex_carbon - mc_gas_ex_carbon)
              / ((ef_gas_per_kwh_th - ef_alt_per_kwh_th) / 1000.0)

    Returns ``None`` when ``ef_gas_per_kwh_th <= ef_alt_per_kwh_th`` (non-abating).

    Args:
        params: Dict with fuel/electricity prices (EUR/kWh), efficiencies/COP,
            emission factors (kgCO2/kWh), and optional O&M costs (EUR/kWh_th).

    Returns:
        Dict with gas reference metrics and per-technology switching prices
        under ``scope1_only`` and ``scope1_and_2``.
    """
    _require_mapping(params, "params")
    elec_price = _require_finite_float(
        params["electricity_price_eur_per_kwh"], "electricity_price_eur_per_kwh"
    )
    gas_price = _require_non_negative(
        params["gas_price_eur_per_kwh"], "gas_price_eur_per_kwh"
    )
    eta_gas = _require_efficiency(params.get("eta_gas", _DEFAULT_ETA_GAS), "eta_gas")
    gas_co2 = _require_non_negative(
        params.get("gas_co2_kg_per_kwh_fuel", _DEFAULT_GAS_CO2_KG_PER_KWH_FUEL),
        "gas_co2_kg_per_kwh_fuel",
    )
    om_gas = _require_non_negative(
        params.get("om_gas_eur_per_kwh_th", 0.0), "om_gas_eur_per_kwh_th"
    )

    eta_eb = _require_efficiency(
        params.get("eta_elec_boiler", _DEFAULT_ETA_ELEC_BOILER), "eta_elec_boiler"
    )
    om_eb = _require_non_negative(
        params.get("om_elec_boiler_eur_per_kwh_th", 0.0),
        "om_elec_boiler_eur_per_kwh_th",
    )

    cop_hthp = _require_cop(params.get("cop_hthp", _DEFAULT_COP_HTHP), "cop_hthp")
    om_hp = _require_non_negative(
        params.get("om_hthp_eur_per_kwh_th", 0.0), "om_hthp_eur_per_kwh_th"
    )

    eta_cf = _require_efficiency(
        params.get("eta_clean_fuel", _DEFAULT_ETA_CLEAN_FUEL), "eta_clean_fuel"
    )
    cf_price = _require_non_negative(
        params.get("clean_fuel_eur_per_kwh", _DEFAULT_CLEAN_FUEL_EUR_PER_KWH),
        "clean_fuel_eur_per_kwh",
    )
    cf_co2 = _require_non_negative(
        params.get(
            "clean_fuel_co2_kg_per_kwh_fuel",
            _DEFAULT_CLEAN_FUEL_CO2_KG_PER_KWH_FUEL,
        ),
        "clean_fuel_co2_kg_per_kwh_fuel",
    )
    om_cf = _require_non_negative(
        params.get("om_clean_fuel_eur_per_kwh_th", 0.0),
        "om_clean_fuel_eur_per_kwh_th",
    )

    grid_co2 = _require_non_negative(
        params.get("grid_co2_kg_per_kwh", _DEFAULT_GRID_CO2_KG_PER_KWH),
        "grid_co2_kg_per_kwh",
    )

    mc_gas_ex = gas_price / eta_gas + om_gas
    ef_gas_th = gas_co2 / eta_gas

    mc_eb_ex = elec_price / eta_eb + om_eb
    ef_eb_s1 = 0.0
    ef_eb_s12 = grid_co2 / eta_eb

    mc_hp_ex = elec_price / cop_hthp + om_hp
    ef_hp_s1 = 0.0
    ef_hp_s12 = grid_co2 / cop_hthp

    mc_cf_ex = cf_price / eta_cf + om_cf
    ef_cf_th = cf_co2 / eta_cf

    def _entry(mc_alt: float, ef_alt: float) -> dict[str, Any]:
        csp = _single_switching_price(mc_alt, mc_gas_ex, ef_alt, ef_gas_th)
        return {
            "mc_ex_carbon_eur_per_kwh_th": mc_alt,
            "ef_kg_per_kwh_th": ef_alt,
            "abatement_kg_per_kwh_th": ef_gas_th - ef_alt,
            "is_abating": csp is not None,
            "carbon_switching_price_eur_per_tco2": csp,
        }

    return {
        "gas_boiler": {
            "mc_ex_carbon_eur_per_kwh_th": mc_gas_ex,
            "ef_kg_per_kwh_th": ef_gas_th,
        },
        "scope1_only": {
            "electric_boiler": _entry(mc_eb_ex, ef_eb_s1),
            "hthp": _entry(mc_hp_ex, ef_hp_s1),
            "clean_fuel_burner": _entry(mc_cf_ex, ef_cf_th),
        },
        "scope1_and_2": {
            "electric_boiler": _entry(mc_eb_ex, ef_eb_s12),
            "hthp": _entry(mc_hp_ex, ef_hp_s12),
            "clean_fuel_burner": _entry(mc_cf_ex, ef_cf_th),
        },
    }


# ---------------------------------------------------------------------------
# Public API 3: EU ETS Phase 4 & EU CBAM (2023/956) Accounting
# ---------------------------------------------------------------------------
def _compute_surrender_carbon_cost(
    step_covered_tco2: list[float],
    eua_prices: list[float],
    free_allocation_tco2: float,
    tradeable_free_allocation: bool,
) -> tuple[float, float, float, float, float, float]:
    """Compute exact gross/net carbon cost & chargeable/surplus allowances.

    Returns:
        ``(total_covered, chargeable, surplus, gross_cost, credit, net_cost)``
    """
    n_steps = len(step_covered_tco2)
    total_covered = math.fsum(step_covered_tco2)
    gross_cost = math.fsum(
        e * p for e, p in zip(step_covered_tco2, eua_prices, strict=True)
    )
    chargeable = max(0.0, total_covered - free_allocation_tco2)
    surplus = max(0.0, free_allocation_tco2 - total_covered)

    if free_allocation_tco2 <= 0.0:
        return total_covered, chargeable, surplus, gross_cost, 0.0, gross_cost

    p_min = min(eua_prices)
    p_max = max(eua_prices)

    if tradeable_free_allocation:
        settlement_price = p_min if p_min == p_max else math.fsum(eua_prices) / n_steps
        credit = free_allocation_tco2 * settlement_price
        net_cost = gross_cost - credit
        return total_covered, chargeable, surplus, gross_cost, credit, net_cost

    if chargeable <= 0.0:
        return total_covered, 0.0, surplus, gross_cost, gross_cost, 0.0

    if p_min == p_max:
        net_cost = chargeable * p_min
        credit = gross_cost - net_cost
        return total_covered, chargeable, 0.0, gross_cost, credit, net_cost

    # Fungible free allowances cover the highest-EUA-price tonnes first.
    pairs = sorted(
        zip(eua_prices, step_covered_tco2, strict=True),
        key=lambda x: x[0],
        reverse=True,
    )
    remaining_free = free_allocation_tco2
    chargeable_terms: list[float] = []
    for price, emitted in pairs:
        if remaining_free > 0.0:
            covered_free = min(emitted, remaining_free)
            remaining_free -= covered_free
            rem_emitted = emitted - covered_free
            if rem_emitted > 0.0:
                chargeable_terms.append(rem_emitted * price)
        else:
            chargeable_terms.append(emitted * price)
    net_cost = math.fsum(chargeable_terms)
    credit = gross_cost - net_cost
    return total_covered, chargeable, 0.0, gross_cost, credit, net_cost


def compute_ets_cbam_accounting(params: Mapping[str, object]) -> dict[str, Any]:
    """Compute EU ETS Phase 4 & EU CBAM (2023/956) compliance accounting.

    Args:
        params: Dict containing ``year``, ``scope1_emissions_tco2``,
            ``scope2_emissions_tco2``, ``eua_price_eur_per_tco2``, and optional
            ``production_tonnes``, ``benchmark_tco2_per_tonne``,
            ``include_scope2_in_carbon_price``, ``tradeable_free_allocation``.

    Returns:
        Dict with statutory phase-in factor, free allocation, Scope 1/2/covered
        emissions, Specific Embedded Emissions (SEE), chargeable liability,
        and gross/net carbon costs.
    """
    _require_mapping(params, "params")
    year_obj = params.get("year", 2026)
    if isinstance(year_obj, bool) or not isinstance(year_obj, int):
        raise ValueError(f"'year' must be an integer, got {type(year_obj).__name__}")
    phase_in = cbam_phase_in_factor(year_obj)
    free_alloc_factor = 1.0 - phase_in

    scope1 = _require_non_negative(
        params["scope1_emissions_tco2"], "scope1_emissions_tco2"
    )
    scope2 = _require_non_negative(
        params.get("scope2_emissions_tco2", 0.0), "scope2_emissions_tco2"
    )
    eua_price = _require_non_negative(
        params["eua_price_eur_per_tco2"], "eua_price_eur_per_tco2"
    )
    production_tonnes = _require_non_negative(
        params.get("production_tonnes", 0.0), "production_tonnes"
    )
    benchmark = _require_non_negative(
        params.get("benchmark_tco2_per_tonne", 0.0), "benchmark_tco2_per_tonne"
    )
    include_scope2 = _require_bool(
        params.get("include_scope2_in_carbon_price", False),
        "include_scope2_in_carbon_price",
    )
    tradeable = _require_bool(
        params.get("tradeable_free_allocation", False),
        "tradeable_free_allocation",
    )

    total_emissions = scope1 + scope2
    covered = total_emissions if include_scope2 else scope1
    free_alloc = production_tonnes * benchmark * free_alloc_factor
    chargeable = max(0.0, covered - free_alloc)
    surplus = max(0.0, free_alloc - covered)
    gross_cost = covered * eua_price
    if tradeable:
        credit = free_alloc * eua_price
        net_cost = gross_cost - credit
    else:
        net_cost = chargeable * eua_price
        credit = gross_cost - net_cost

    see_covered: float | None = (
        covered / production_tonnes if production_tonnes > 0.0 else None
    )
    see_s1: float | None = (
        scope1 / production_tonnes if production_tonnes > 0.0 else None
    )
    see_s12: float | None = (
        total_emissions / production_tonnes if production_tonnes > 0.0 else None
    )

    return {
        "year": year_obj,
        "cbam_phase_in_factor": phase_in,
        "free_allocation_factor": free_alloc_factor,
        "include_scope2_in_carbon_price": include_scope2,
        "tradeable_free_allocation": tradeable,
        "production_tonnes": production_tonnes,
        "benchmark_tco2_per_tonne": benchmark,
        "scope1_emissions_tco2": scope1,
        "scope2_emissions_tco2": scope2,
        "total_emissions_tco2": total_emissions,
        "covered_emissions_tco2": covered,
        "free_allocation_tco2": free_alloc,
        "chargeable_emissions_tco2": chargeable,
        "surplus_free_allowances_tco2": surplus,
        "gross_carbon_cost_eur": gross_cost,
        "free_allocation_credit_eur": credit,
        "net_carbon_cost_eur": net_cost,
        "specific_embedded_emissions_tco2_per_tonne": see_covered,
        "see_scope1_tco2_per_tonne": see_s1,
        "see_scope12_tco2_per_tonne": see_s12,
    }


# ---------------------------------------------------------------------------
# Exact single-step multi-fuel LP solver & O(1) merit-order supply curve
# ---------------------------------------------------------------------------
def _can_use_exact_1d_blocks(
    q_hp_max: float,
    cop: float,
    om_hp: float,
    q_eb_max: float,
    eta_eb: float,
    om_eb: float,
    e1_cap: float,
    p1: float,
    p2: float,
) -> bool:
    """Return True when 1D sorted merit-order blocks are mathematically exact."""
    if q_hp_max <= 0.0 or q_eb_max <= 0.0:
        return True
    a = 1.0 / cop
    b = 1.0 / eta_eb
    # If Segment 1 alone can power both HP and EB at full output simultaneously,
    # the electrical bus never binds and all 4 generators are strictly separable.
    if q_hp_max * a + q_eb_max * b <= e1_cap:
        return True
    if p1 < 0.0 or p2 < 0.0:
        return False
    return (p1 * a + om_hp <= p1 * b + om_eb) and (p2 * a + om_hp <= p2 * b + om_eb)


def _build_1d_blocks(
    q_gas_max: float,
    mc_gas: float,
    q_cf_max: float,
    mc_cf: float,
    q_hp_max: float,
    cop: float,
    om_hp: float,
    q_eb_max: float,
    eta_eb: float,
    om_eb: float,
    e1_cap: float,
    p1: float,
    e2_cap: float,
    p2: float,
) -> list[tuple[float, float, int]]:
    """Build exact sorted thermal supply blocks ``(mc_eur_per_kwh_th, cap_kw_th, asset_id)``."""
    blocks: list[tuple[float, float, int]] = []
    if q_gas_max > 0.0:
        blocks.append((mc_gas, q_gas_max, _ASSET_GAS))
    if q_cf_max > 0.0:
        blocks.append((mc_cf, q_cf_max, _ASSET_CF))

    # Allocate electrical bus segments e1 then e2 to HT-HP first, then electric boiler.
    rem_e1 = e1_cap
    rem_e2 = e2_cap
    a = 1.0 / cop
    b = 1.0 / eta_eb

    if q_hp_max > 0.0:
        hp_left = q_hp_max
        if rem_e1 > 0.0:
            q1 = hp_left if rem_e1 == math.inf else min(hp_left, rem_e1 * cop)
            if q1 > 0.0:
                blocks.append((p1 * a + om_hp, q1, _ASSET_HP))
                hp_left -= q1
                if rem_e1 != math.inf:
                    rem_e1 = max(0.0, rem_e1 - q1 * a)
        if hp_left > 0.0 and rem_e2 > 0.0:
            q2 = hp_left if rem_e2 == math.inf else min(hp_left, rem_e2 * cop)
            if q2 > 0.0:
                blocks.append((p2 * a + om_hp, q2, _ASSET_HP))
                if rem_e2 != math.inf:
                    rem_e2 = max(0.0, rem_e2 - q2 * a)

    if q_eb_max > 0.0:
        eb_left = q_eb_max
        if rem_e1 > 0.0:
            q1 = eb_left if rem_e1 == math.inf else min(eb_left, rem_e1 * eta_eb)
            if q1 > 0.0:
                blocks.append((p1 * b + om_eb, q1, _ASSET_EB))
                eb_left -= q1
        if eb_left > 0.0 and rem_e2 > 0.0:
            q2 = eb_left if rem_e2 == math.inf else min(eb_left, rem_e2 * eta_eb)
            if q2 > 0.0:
                blocks.append((p2 * b + om_eb, q2, _ASSET_EB))

    blocks.sort(key=lambda blk: blk[0])
    return blocks


def _dispatch_from_1d_blocks(
    demand_kw: float,
    blocks: list[tuple[float, float, int]],
    cop: float,
    eta_eb: float,
    p_pv: float,
    p_elec_pv: float,
    g_cap: float,
    p_elec_grid: float,
    pv_first: bool,
) -> tuple[float, float, float, float, float, float, float, float, float, float]:
    """Dispatch ``demand_kw`` over sorted 1D blocks and return exact marginals.

    Returns:
        ``(q_gas, q_cf, q_hp, q_eb, unmet, grid_imp, pv_used, cost_rate, mc_up, mc_dn)``
    """
    q_gas = 0.0
    q_cf = 0.0
    q_hp = 0.0
    q_eb = 0.0
    rem = demand_kw
    cost_rate = 0.0
    mc_dn = -math.inf
    mc_up = math.inf

    for mc, cap, aid in blocks:
        if rem > 0.0:
            take = rem if rem < cap else cap
            if take > 0.0:
                if aid == _ASSET_GAS:
                    q_gas += take
                elif aid == _ASSET_CF:
                    q_cf += take
                elif aid == _ASSET_HP:
                    q_hp += take
                else:
                    q_eb += take
                cost_rate += take * mc
                rem -= take
                mc_dn = mc
                if cap - take > 1e-12 and mc_up == math.inf:
                    mc_up = mc
        elif mc_up == math.inf:
            mc_up = mc

    unmet = rem if rem > 0.0 else 0.0
    p_el = (q_hp / cop if q_hp > 0.0 else 0.0) + (q_eb / eta_eb if q_eb > 0.0 else 0.0)
    if pv_first:
        pv_used = p_el if p_el < p_pv else p_pv
        grid_imp = max(0.0, p_el - pv_used)
        if grid_imp > g_cap:
            grid_imp = g_cap
    else:
        grid_imp = p_el if p_el < g_cap else g_cap
        pv_used = max(0.0, p_el - grid_imp)
        if pv_used > p_pv:
            pv_used = p_pv

    # Keep p_elec_pv/p_elec_grid used only via block costs (exact identity).
    _ = p_elec_pv, p_elec_grid
    return q_gas, q_cf, q_hp, q_eb, unmet, grid_imp, pv_used, cost_rate, mc_up, mc_dn


def _solve_step_lp_2d(
    demand_kw: float,
    q_gas_max: float,
    mc_gas: float,
    q_cf_max: float,
    mc_cf: float,
    q_hp_max: float,
    cop: float,
    om_hp: float,
    q_eb_max: float,
    eta_eb: float,
    om_eb: float,
    p_pv: float,
    p_elec_pv: float,
    g_cap: float,
    p_elec_grid: float,
    e1_cap: float,
    p1: float,
    e2_cap: float,
    p2: float,
    pv_first: bool,
) -> tuple[float, float, float, float, float, float, float, float]:
    """Exact 2D vertex LP solver for general negative-price / inverted-OM steps."""
    e_max = e1_cap + e2_cap
    a = 1.0 / cop
    b = 1.0 / eta_eb

    hp_feas = min(q_hp_max, e_max * cop) if e_max != math.inf else q_hp_max
    rem_e = math.inf if e_max == math.inf else max(0.0, e_max - hp_feas * a)
    eb_feas = min(q_eb_max, rem_e * eta_eb) if rem_e != math.inf else q_eb_max
    max_total_heat = q_gas_max + q_cf_max + hp_feas + eb_feas

    if demand_kw > max_total_heat:
        unmet = demand_kw - max_total_heat
        p_el = hp_feas * a + eb_feas * b
        if pv_first:
            pv_used = min(p_el, p_pv)
            grid_imp = min(g_cap, max(0.0, p_el - pv_used))
        else:
            grid_imp = min(p_el, g_cap)
            pv_used = min(p_pv, max(0.0, p_el - grid_imp))
        cost_rate = (
            q_gas_max * mc_gas
            + q_cf_max * mc_cf
            + hp_feas * om_hp
            + eb_feas * om_eb
            + pv_used * p_elec_pv
            + grid_imp * p_elec_grid
        )
        return (
            q_gas_max,
            q_cf_max,
            hp_feas,
            eb_feas,
            unmet,
            grid_imp,
            pv_used,
            cost_rate,
        )

    if mc_gas <= mc_cf:
        f1_cap = q_gas_max
        f1_mc = mc_gas
        f2_mc = mc_cf
        gas_is_f1 = True
    else:
        f1_cap = q_cf_max
        f1_mc = mc_cf
        f2_mc = mc_gas
        gas_is_f1 = False

    s_min = max(0.0, demand_kw - q_gas_max - q_cf_max)
    s_f1 = max(0.0, demand_kw - f1_cap)

    eps = 1e-11 * max(1.0, demand_kw, q_hp_max, q_eb_max)
    best_cost = math.inf
    best_hp = 0.0
    best_eb = 0.0

    # Build small candidate list without closure allocation.
    candidates: list[tuple[float, float]] = [
        (0.0, 0.0),
        (0.0, q_eb_max),
        (q_hp_max, 0.0),
        (q_hp_max, q_eb_max),
        (0.0, s_min),
        (0.0, s_f1),
        (0.0, demand_kw),
        (q_hp_max, s_min - q_hp_max),
        (q_hp_max, s_f1 - q_hp_max),
        (q_hp_max, demand_kw - q_hp_max),
        (s_min, 0.0),
        (s_f1, 0.0),
        (demand_kw, 0.0),
        (s_min - q_eb_max, q_eb_max),
        (s_f1 - q_eb_max, q_eb_max),
        (demand_kw - q_eb_max, q_eb_max),
    ]

    denom = b - a
    has_denom = abs(denom) > 1e-12
    for ev in (e1_cap, e_max):
        if ev == math.inf:
            continue
        candidates.append((0.0, ev * eta_eb))
        candidates.append((q_hp_max, (ev - q_hp_max * a) * eta_eb))
        candidates.append((ev * cop, 0.0))
        candidates.append(((ev - q_eb_max * b) * cop, q_eb_max))
        if has_denom:
            inv_denom = 1.0 / denom
            qh1 = (b * s_min - ev) * inv_denom
            candidates.append((qh1, s_min - qh1))
            qh2 = (b * s_f1 - ev) * inv_denom
            candidates.append((qh2, s_f1 - qh2))
            qh3 = (b * demand_kw - ev) * inv_denom
            candidates.append((qh3, demand_kw - qh3))

    for qh, qe in candidates:
        if qh < -eps or qh > q_hp_max + eps or qe < -eps or qe > q_eb_max + eps:
            continue
        if qh < 0.0:
            qh = 0.0
        elif qh > q_hp_max:
            qh = q_hp_max
        if qe < 0.0:
            qe = 0.0
        elif qe > q_eb_max:
            qe = q_eb_max
        s_el = qh + qe
        if s_el < s_min - eps or s_el > demand_kw + eps:
            continue
        p_el = qh * a + qe * b
        if p_el > e_max + eps:
            continue
        rem_heat = demand_kw - s_el
        if rem_heat < 0.0:
            rem_heat = 0.0
        q_f1 = rem_heat if rem_heat < f1_cap else f1_cap
        q_f2 = rem_heat - q_f1
        elec_cost = p_el * p1 if p_el <= e1_cap else e1_cap * p1 + (p_el - e1_cap) * p2
        total = q_f1 * f1_mc + q_f2 * f2_mc + elec_cost + qh * om_hp + qe * om_eb
        if total < best_cost - 1e-14 * max(1.0, abs(total)):
            best_cost = total
            best_hp = qh
            best_eb = qe

    q_hp = best_hp
    q_eb = best_eb
    rem_heat = max(0.0, demand_kw - q_hp - q_eb)
    q_f1 = min(rem_heat, f1_cap)
    q_f2 = max(0.0, rem_heat - q_f1)
    if gas_is_f1:
        q_gas, q_cf = q_f1, q_f2
    else:
        q_cf, q_gas = q_f1, q_f2

    p_el = q_hp * a + q_eb * b
    if pv_first:
        pv_used = min(p_el, p_pv)
        grid_imp = min(g_cap, max(0.0, p_el - pv_used))
    else:
        grid_imp = min(p_el, g_cap)
        pv_used = min(p_pv, max(0.0, p_el - grid_imp))

    cost_rate = (
        q_gas * mc_gas
        + q_cf * mc_cf
        + q_hp * om_hp
        + q_eb * om_eb
        + pv_used * p_elec_pv
        + grid_imp * p_elec_grid
    )
    return q_gas, q_cf, q_hp, q_eb, 0.0, grid_imp, pv_used, cost_rate


def _solve_step_lp(
    demand_kw: float,
    q_gas_max: float,
    mc_gas: float,
    q_cf_max: float,
    mc_cf: float,
    q_hp_max: float,
    cop: float,
    om_hp: float,
    q_eb_max: float,
    eta_eb: float,
    om_eb: float,
    p_pv: float,
    p_elec_pv: float,
    g_cap: float,
    p_elec_grid: float,
) -> tuple[float, float, float, float, float, float, float, float]:
    """Solve the exact single-step multi-carrier dispatch LP analytically."""
    if demand_kw <= 0.0:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0

    if p_elec_pv <= p_elec_grid:
        e1_cap, p1, e2_cap, p2, pv_first = p_pv, p_elec_pv, g_cap, p_elec_grid, True
    else:
        e1_cap, p1, e2_cap, p2, pv_first = g_cap, p_elec_grid, p_pv, p_elec_pv, False

    if _can_use_exact_1d_blocks(
        q_hp_max, cop, om_hp, q_eb_max, eta_eb, om_eb, e1_cap, p1, p2
    ):
        blocks = _build_1d_blocks(
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            e1_cap,
            p1,
            e2_cap,
            p2,
        )
        res = _dispatch_from_1d_blocks(
            demand_kw,
            blocks,
            cop,
            eta_eb,
            p_pv,
            p_elec_pv,
            g_cap,
            p_elec_grid,
            pv_first,
        )
        return res[:8]

    return _solve_step_lp_2d(
        demand_kw,
        q_gas_max,
        mc_gas,
        q_cf_max,
        mc_cf,
        q_hp_max,
        cop,
        om_hp,
        q_eb_max,
        eta_eb,
        om_eb,
        p_pv,
        p_elec_pv,
        g_cap,
        p_elec_grid,
        e1_cap,
        p1,
        e2_cap,
        p2,
        pv_first,
    )


def _solve_step_with_marginals(
    demand_kw: float,
    q_gas_max: float,
    mc_gas: float,
    q_cf_max: float,
    mc_cf: float,
    q_hp_max: float,
    cop: float,
    om_hp: float,
    q_eb_max: float,
    eta_eb: float,
    om_eb: float,
    p_pv: float,
    p_elec_pv: float,
    g_cap: float,
    p_elec_grid: float,
) -> tuple[float, float, float, float, float, float, float, float, float, float]:
    """Solve single-step LP and return exact right/left local marginal costs."""
    if p_elec_pv <= p_elec_grid:
        e1_cap, p1, e2_cap, p2, pv_first = p_pv, p_elec_pv, g_cap, p_elec_grid, True
    else:
        e1_cap, p1, e2_cap, p2, pv_first = g_cap, p_elec_grid, p_pv, p_elec_pv, False

    if _can_use_exact_1d_blocks(
        q_hp_max, cop, om_hp, q_eb_max, eta_eb, om_eb, e1_cap, p1, p2
    ):
        blocks = _build_1d_blocks(
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            e1_cap,
            p1,
            e2_cap,
            p2,
        )
        return _dispatch_from_1d_blocks(
            demand_kw,
            blocks,
            cop,
            eta_eb,
            p_pv,
            p_elec_pv,
            g_cap,
            p_elec_grid,
            pv_first,
        )

    base = _solve_step_lp_2d(
        demand_kw,
        q_gas_max,
        mc_gas,
        q_cf_max,
        mc_cf,
        q_hp_max,
        cop,
        om_hp,
        q_eb_max,
        eta_eb,
        om_eb,
        p_pv,
        p_elec_pv,
        g_cap,
        p_elec_grid,
        e1_cap,
        p1,
        e2_cap,
        p2,
        pv_first,
    )
    delta = max(1e-3, 1e-4 * max(1.0, demand_kw))
    r_up = _solve_step_lp_2d(
        demand_kw + delta,
        q_gas_max,
        mc_gas,
        q_cf_max,
        mc_cf,
        q_hp_max,
        cop,
        om_hp,
        q_eb_max,
        eta_eb,
        om_eb,
        p_pv,
        p_elec_pv,
        g_cap,
        p_elec_grid,
        e1_cap,
        p1,
        e2_cap,
        p2,
        pv_first,
    )
    mc_up = math.inf if r_up[4] > 1e-9 else (r_up[7] - base[7]) / delta

    if demand_kw <= 1e-12:
        mc_dn = -math.inf
    else:
        d_step = min(delta, demand_kw)
        r_dn = _solve_step_lp_2d(
            demand_kw - d_step,
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            p_pv,
            p_elec_pv,
            g_cap,
            p_elec_grid,
            e1_cap,
            p1,
            e2_cap,
            p2,
            pv_first,
        )
        mc_dn = (base[7] - r_dn[7]) / d_step
    return (*base, mc_up, mc_dn)


# ---------------------------------------------------------------------------
# Full-horizon dispatch evaluation & TES arbitrage optimizer
# ---------------------------------------------------------------------------
def _assemble_dispatch(
    inputs: _ValidatedInputs,
    strategy: str,
    shadow_multiplier: float,
    peak_grid_cap_kw: float | None,
    gas_heat: list[float],
    eb_heat: list[float],
    hp_heat: list[float],
    cf_heat: list[float],
    unmet_heat: list[float],
    tes_charge: list[float],
    tes_discharge: list[float],
    tes_energy: list[float],
    tes_soc: list[float],
    tes_standby_loss: list[float],
    eb_elec: list[float],
    hp_elec: list[float],
    total_elec: list[float],
    grid_imp: list[float],
    pv_used: list[float],
    pv_surplus: list[float],
    step_cost_rate: list[float],
    mc_supply: list[float],
    mc_avoid: list[float],
) -> _DispatchResult:
    """Aggregate all flows, costs, and EU ETS/CBAM liabilities using math.fsum."""
    dt = inputs.dt_hours
    gb = inputs.gas_boiler
    eb = inputs.electric_boiler
    hp = inputs.hthp
    cf = inputs.clean_fuel
    ets = inputs.ets_cbam

    inv_eta_gas = 1.0 / gb.eta_gas
    inv_eta_cf = 1.0 / cf.eta_clean_fuel

    gas_fuel_kwh = [q * dt * inv_eta_gas for q in gas_heat]
    clean_fuel_kwh = [q * dt * inv_eta_cf for q in cf_heat]

    scope1_kg = [
        gf * gb.gas_co2_kg_per_kwh_fuel + cff * cf.clean_fuel_co2_kg_per_kwh_fuel
        for gf, cff in zip(gas_fuel_kwh, clean_fuel_kwh, strict=True)
    ]
    scope2_kg = [
        g * dt * g_ef
        for g, g_ef in zip(grid_imp, inputs.grid_co2_kg_per_kwh, strict=True)
    ]

    if ets.include_scope2_in_carbon_price:
        step_covered_tco2 = [
            (s1 + s2) / 1000.0 for s1, s2 in zip(scope1_kg, scope2_kg, strict=True)
        ]
    else:
        step_covered_tco2 = [s1 / 1000.0 for s1 in scope1_kg]

    scope1_tco2 = math.fsum(scope1_kg) / 1000.0
    scope2_tco2 = math.fsum(scope2_kg) / 1000.0
    total_emissions_tco2 = scope1_tco2 + scope2_tco2

    (
        covered_tco2,
        chargeable_tco2,
        surplus_tco2,
        gross_carbon_eur,
        free_credit_eur,
        net_carbon_eur,
    ) = _compute_surrender_carbon_cost(
        step_covered_tco2,
        inputs.eua_price_eur_per_tco2,
        ets.free_allocation_tco2,
        ets.tradeable_free_allocation,
    )

    fuel_cost_eur = math.fsum(
        gf * gp + cff * cp
        for gf, gp, cff, cp in zip(
            gas_fuel_kwh,
            inputs.gas_price_eur_per_kwh,
            clean_fuel_kwh,
            cf.price_series,
            strict=True,
        )
    )
    grid_import_cost_eur = math.fsum(
        g * dt * ep
        for g, ep in zip(grid_imp, inputs.elec_price_eur_per_kwh, strict=True)
    )
    pv_export_revenue_eur = math.fsum(
        s * dt * px
        for s, px in zip(pv_surplus, inputs.pv_export_price_eur_per_kwh, strict=True)
    )
    elec_cost_eur = grid_import_cost_eur - pv_export_revenue_eur
    om_cost_eur = math.fsum(
        (
            qg * gb.om_eur_per_kwh_th
            + qe * eb.om_eur_per_kwh_th
            + qh * hp.om_eur_per_kwh_th
            + qc * cf.om_eur_per_kwh_th
        )
        * dt
        for qg, qe, qh, qc in zip(gas_heat, eb_heat, hp_heat, cf_heat, strict=True)
    )
    peak_grid_import_kw = max(grid_imp) if grid_imp else 0.0
    demand_charge_eur = peak_grid_import_kw * inputs.demand_charge_eur_per_kw
    energy_om_cost_eur = fuel_cost_eur + elec_cost_eur + om_cost_eur + demand_charge_eur
    total_cost_eur = energy_om_cost_eur + net_carbon_eur
    unmet_heat_kwh = math.fsum(u * dt for u in unmet_heat)

    return _DispatchResult(
        strategy=strategy,
        shadow_multiplier=shadow_multiplier,
        peak_grid_cap_kw=peak_grid_cap_kw,
        gas_heat_kw=gas_heat,
        eb_heat_kw=eb_heat,
        hp_heat_kw=hp_heat,
        cf_heat_kw=cf_heat,
        unmet_heat_kw=unmet_heat,
        tes_charge_kw=tes_charge,
        tes_discharge_kw=tes_discharge,
        tes_energy_kwh=tes_energy,
        tes_soc=tes_soc,
        tes_standby_loss_kwh=tes_standby_loss,
        eb_elec_kw=eb_elec,
        hp_elec_kw=hp_elec,
        total_elec_kw=total_elec,
        grid_import_kw=grid_imp,
        pv_self_consumed_kw=pv_used,
        pv_surplus_kw=pv_surplus,
        gas_fuel_kwh=gas_fuel_kwh,
        clean_fuel_kwh=clean_fuel_kwh,
        scope1_kg=scope1_kg,
        scope2_kg=scope2_kg,
        fuel_cost_eur=fuel_cost_eur,
        grid_import_cost_eur=grid_import_cost_eur,
        pv_export_revenue_eur=pv_export_revenue_eur,
        elec_cost_eur=elec_cost_eur,
        om_cost_eur=om_cost_eur,
        demand_charge_eur=demand_charge_eur,
        energy_om_cost_eur=energy_om_cost_eur,
        gross_carbon_cost_eur=gross_carbon_eur,
        free_allocation_credit_eur=free_credit_eur,
        net_carbon_cost_eur=net_carbon_eur,
        total_cost_eur=total_cost_eur,
        scope1_tco2=scope1_tco2,
        scope2_tco2=scope2_tco2,
        total_emissions_tco2=total_emissions_tco2,
        covered_emissions_tco2=covered_tco2,
        chargeable_emissions_tco2=chargeable_tco2,
        surplus_free_allowances_tco2=surplus_tco2,
        peak_grid_import_kw=peak_grid_import_kw,
        unmet_heat_kwh=unmet_heat_kwh,
        step_cost_rate=step_cost_rate,
        mc_supply_th=mc_supply,
        mc_avoid_th=mc_avoid,
    )


def _passive_tes_trajectory(
    inputs: _ValidatedInputs,
) -> tuple[list[float], list[float], list[float]]:
    """Compute passive TES trajectory (Q_ch = Q_dis = 0) with Newton standby decay."""
    tes = inputs.tes
    n = inputs.n_steps
    if not tes.enabled:
        return [0.0] * (n + 1), [0.0] * (n + 1), [0.0] * n
    e_min = tes.soc_min * tes.capacity_kwh_th
    gamma = (1.0 - tes.standby_loss_per_hour) ** inputs.dt_hours
    one_minus_gamma = 1.0 - gamma
    inv_cap = 1.0 / tes.capacity_kwh_th
    energies = [0.0] * (n + 1)
    socs = [0.0] * (n + 1)
    losses = [0.0] * n
    e_cur = tes.soc_init * tes.capacity_kwh_th
    energies[0] = e_cur
    socs[0] = tes.soc_init
    for t in range(n):
        loss = one_minus_gamma * max(0.0, e_cur - e_min)
        e_next = e_cur - loss
        losses[t] = loss
        energies[t + 1] = e_next
        socs[t + 1] = e_next * inv_cap
        e_cur = e_next
    return energies, socs, losses


def _run_baseline_gas_only(inputs: _ValidatedInputs) -> _DispatchResult:
    """Run gas-boiler-only baseline (no electrification, clean fuel, or TES)."""
    n = inputs.n_steps
    gb_max = inputs.gas_boiler.max_th_kw
    gas_heat = [0.0] * n
    unmet_heat = [0.0] * n
    zeros = [0.0] * n
    pv_surplus = list(inputs.pv_generation_kw)
    for t, d in enumerate(inputs.heat_demand_kw_th):
        if d <= gb_max:
            gas_heat[t] = d
        else:
            gas_heat[t] = gb_max
            unmet_heat[t] = d - gb_max

    tes_energy, tes_soc, tes_losses = _passive_tes_trajectory(inputs)
    return _assemble_dispatch(
        inputs=inputs,
        strategy="baseline_gas_only",
        shadow_multiplier=0.0,
        peak_grid_cap_kw=0.0,
        gas_heat=gas_heat,
        eb_heat=zeros,
        hp_heat=zeros,
        cf_heat=zeros,
        unmet_heat=unmet_heat,
        tes_charge=zeros,
        tes_discharge=zeros,
        tes_energy=tes_energy,
        tes_soc=tes_soc,
        tes_standby_loss=tes_losses,
        eb_elec=zeros,
        hp_elec=zeros,
        total_elec=zeros,
        grid_imp=zeros,
        pv_used=zeros,
        pv_surplus=pv_surplus,
        step_cost_rate=zeros,
        mc_supply=zeros,
        mc_avoid=zeros,
    )


def _run_direct_hybrid(
    inputs: _ValidatedInputs,
    shadow_multiplier: float,
    peak_grid_cap_kw: float | None,
    *,
    compute_marginals: bool = False,
) -> _DispatchResult:
    """Run exact per-step hybrid merit-order dispatch without active TES."""
    n = inputs.n_steps
    gb = inputs.gas_boiler
    eb = inputs.electric_boiler
    hp = inputs.hthp
    cf = inputs.clean_fuel
    inc_s2 = inputs.ets_cbam.include_scope2_in_carbon_price

    inv_eta_gas = 1.0 / gb.eta_gas
    ef_gas_th_t = (gb.gas_co2_kg_per_kwh_fuel * inv_eta_gas) / 1000.0
    inv_eta_cf = 1.0 / cf.eta_clean_fuel
    ef_cf_th_t = (cf.clean_fuel_co2_kg_per_kwh_fuel * inv_eta_cf) / 1000.0
    inv_eta_eb = 1.0 / eb.eta_elec_boiler

    if inputs.grid_import_limit_kw is None:
        g_cap_eff = math.inf if peak_grid_cap_kw is None else peak_grid_cap_kw
    elif peak_grid_cap_kw is None:
        g_cap_eff = inputs.grid_import_limit_kw
    else:
        g_cap_eff = min(inputs.grid_import_limit_kw, peak_grid_cap_kw)

    gas_heat = [0.0] * n
    eb_heat = [0.0] * n
    hp_heat = [0.0] * n
    cf_heat = [0.0] * n
    unmet_heat = [0.0] * n
    eb_elec = [0.0] * n
    hp_elec = [0.0] * n
    total_elec = [0.0] * n
    grid_imp = [0.0] * n
    pv_used = [0.0] * n
    pv_surplus = [0.0] * n
    step_cost = [0.0] * n
    mc_supply = [0.0] * n
    mc_avoid = [0.0] * n

    demands = inputs.heat_demand_kw_th
    ep_list = inputs.elec_price_eur_per_kwh
    gp_list = inputs.gas_price_eur_per_kwh
    eua_list = inputs.eua_price_eur_per_tco2
    gco2_list = inputs.grid_co2_kg_per_kwh
    pv_list = inputs.pv_generation_kw
    pvx_list = inputs.pv_export_price_eur_per_kwh
    cop_list = hp.cop_series
    cfp_list = cf.price_series

    for t in range(n):
        c_eff = shadow_multiplier * eua_list[t]
        mc_gas = gp_list[t] * inv_eta_gas + gb.om_eur_per_kwh_th + ef_gas_th_t * c_eff
        mc_cf = cfp_list[t] * inv_eta_cf + cf.om_eur_per_kwh_th + ef_cf_th_t * c_eff
        p_grid = ep_list[t] + ((gco2_list[t] / 1000.0) * c_eff if inc_s2 else 0.0)
        p_pv_avail = pv_list[t]
        p_pv_mc = pvx_list[t]
        cop_t = cop_list[t]
        d_t = demands[t]

        if compute_marginals:
            qg, qc, qh, qe, um, gi, pvu, cost_rate, mc_up, mc_dn = (
                _solve_step_with_marginals(
                    d_t,
                    gb.max_th_kw,
                    mc_gas,
                    cf.max_th_kw,
                    mc_cf,
                    hp.max_th_kw,
                    cop_t,
                    hp.om_eur_per_kwh_th,
                    eb.max_th_kw,
                    eb.eta_elec_boiler,
                    eb.om_eur_per_kwh_th,
                    p_pv_avail,
                    p_pv_mc,
                    g_cap_eff,
                    p_grid,
                )
            )
            mc_supply[t] = mc_up
            mc_avoid[t] = mc_dn
        else:
            qg, qc, qh, qe, um, gi, pvu, cost_rate = _solve_step_lp(
                d_t,
                gb.max_th_kw,
                mc_gas,
                cf.max_th_kw,
                mc_cf,
                hp.max_th_kw,
                cop_t,
                hp.om_eur_per_kwh_th,
                eb.max_th_kw,
                eb.eta_elec_boiler,
                eb.om_eur_per_kwh_th,
                p_pv_avail,
                p_pv_mc,
                g_cap_eff,
                p_grid,
            )

        gas_heat[t] = qg
        cf_heat[t] = qc
        hp_heat[t] = qh
        eb_heat[t] = qe
        unmet_heat[t] = um
        h_el = qh / cop_t if qh > 0.0 else 0.0
        e_el = qe * inv_eta_eb if qe > 0.0 else 0.0
        hp_elec[t] = h_el
        eb_elec[t] = e_el
        total_elec[t] = h_el + e_el
        grid_imp[t] = gi
        pv_used[t] = pvu
        pv_surplus[t] = max(0.0, p_pv_avail - pvu)
        step_cost[t] = cost_rate

    zeros = [0.0] * n
    tes_energy, tes_soc, tes_losses = _passive_tes_trajectory(inputs)
    return _assemble_dispatch(
        inputs=inputs,
        strategy="hybrid_direct",
        shadow_multiplier=shadow_multiplier,
        peak_grid_cap_kw=peak_grid_cap_kw,
        gas_heat=gas_heat,
        eb_heat=eb_heat,
        hp_heat=hp_heat,
        cf_heat=cf_heat,
        unmet_heat=unmet_heat,
        tes_charge=zeros,
        tes_discharge=zeros,
        tes_energy=tes_energy,
        tes_soc=tes_soc,
        tes_standby_loss=tes_losses,
        eb_elec=eb_elec,
        hp_elec=hp_elec,
        total_elec=total_elec,
        grid_imp=grid_imp,
        pv_used=pv_used,
        pv_surplus=pv_surplus,
        step_cost_rate=step_cost,
        mc_supply=mc_supply,
        mc_avoid=mc_avoid,
    )


def _discounted_future_max(
    values: list[float],
    gamma: float,
    window_steps: int,
) -> list[float]:
    """O(N) monotonic-deque discounted sliding-window future maximum."""
    n = len(values)
    out = [-math.inf] * n
    if n <= 1 or window_steps <= 0:
        return out

    w = min(window_steps, n - 1)
    gamma_pow = [1.0] * (w + 1)
    for k in range(1, w + 1):
        gamma_pow[k] = gamma_pow[k - 1] * gamma

    dq: deque[tuple[int, float]] = deque()
    for t in range(n - 1, -1, -1):
        limit = t + w
        while dq and dq[0][0] > limit:
            dq.popleft()
        if dq:
            tau_best, val_best = dq[0]
            out[t] = gamma_pow[tau_best - t] * val_best
        v_t = values[t]
        if math.isfinite(v_t):
            while dq:
                tau_b, val_b = dq[-1]
                if tau_b - t <= w and val_b * gamma_pow[tau_b - t] <= v_t:
                    dq.pop()
                else:
                    break
            dq.append((t, v_t))
    return out


def _choose_tes_charge_kw(
    demand_kw: float,
    base_cost_rate: float,
    base_unmet: float,
    q_ch_cap: float,
    threshold_ch: float,
    q_gas_max: float,
    mc_gas: float,
    q_cf_max: float,
    mc_cf: float,
    q_hp_max: float,
    cop: float,
    om_hp: float,
    q_eb_max: float,
    eta_eb: float,
    om_eb: float,
    p_pv: float,
    p_elec_pv: float,
    g_cap: float,
    p_elec_grid: float,
) -> float:
    """Find optimal TES charging power q_ch in [0, q_ch_cap] with mc <= threshold."""
    if q_ch_cap <= 1e-12 or base_unmet > 1e-9:
        return 0.0

    if p_elec_pv <= p_elec_grid:
        e1_cap, p1, e2_cap, p2 = p_pv, p_elec_pv, g_cap, p_elec_grid
    else:
        e1_cap, p1, e2_cap, p2 = g_cap, p_elec_grid, p_pv, p_elec_pv

    # O(1) exact analytical path for 1D merit-order blocks (zero bisection).
    if _can_use_exact_1d_blocks(
        q_hp_max, cop, om_hp, q_eb_max, eta_eb, om_eb, e1_cap, p1, p2
    ):
        blocks = _build_1d_blocks(
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            e1_cap,
            p1,
            e2_cap,
            p2,
        )
        cum = 0.0
        q_ch = 0.0
        for mc, cap, _ in blocks:
            end = cum + cap
            if end > demand_kw:
                avail = end - max(cum, demand_kw)
                if mc <= threshold_ch:
                    add = min(avail, q_ch_cap - q_ch)
                    q_ch += add
                    if q_ch >= q_ch_cap - 1e-12:
                        return q_ch_cap
                else:
                    break
            cum = end
        return q_ch

    # General 2D case (negative EPEX with both HP and EB): fast boundary check + short bisection.
    eps = min(q_ch_cap, max(1e-3, 1e-4 * max(1.0, q_ch_cap)))
    r_full = _solve_step_lp(
        demand_kw + q_ch_cap,
        q_gas_max,
        mc_gas,
        q_cf_max,
        mc_cf,
        q_hp_max,
        cop,
        om_hp,
        q_eb_max,
        eta_eb,
        om_eb,
        p_pv,
        p_elec_pv,
        g_cap,
        p_elec_grid,
    )
    if r_full[4] <= 1e-9:
        r_near = _solve_step_lp(
            demand_kw + max(0.0, q_ch_cap - eps),
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            p_pv,
            p_elec_pv,
            g_cap,
            p_elec_grid,
        )
        if (r_full[7] - r_near[7]) / max(1e-12, min(eps, q_ch_cap)) <= threshold_ch:
            return q_ch_cap

    r_eps = _solve_step_lp(
        demand_kw + eps,
        q_gas_max,
        mc_gas,
        q_cf_max,
        mc_cf,
        q_hp_max,
        cop,
        om_hp,
        q_eb_max,
        eta_eb,
        om_eb,
        p_pv,
        p_elec_pv,
        g_cap,
        p_elec_grid,
    )
    if r_eps[4] > 1e-9 or (r_eps[7] - base_cost_rate) / eps >= threshold_ch:
        return 0.0

    lo = 0.0
    hi = q_ch_cap
    for _ in range(8):
        mid = 0.5 * (lo + hi)
        h = min(1e-3 * max(1.0, q_ch_cap), 0.25 * (hi - lo))
        if h <= 1e-12:
            break
        rm = _solve_step_lp(
            demand_kw + mid,
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            p_pv,
            p_elec_pv,
            g_cap,
            p_elec_grid,
        )
        if rm[4] > 1e-9:
            hi = mid
            continue
        rm_p = _solve_step_lp(
            demand_kw + mid + h,
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            p_pv,
            p_elec_pv,
            g_cap,
            p_elec_grid,
        )
        if rm_p[4] > 1e-9:
            hi = mid
        elif (rm_p[7] - rm[7]) / h <= threshold_ch:
            lo = mid
        else:
            hi = mid
    return lo


def _choose_tes_discharge_kw(
    demand_kw: float,
    base_cost_rate: float,
    base_unmet: float,
    q_dis_cap: float,
    threshold_dis: float,
    q_gas_max: float,
    mc_gas: float,
    q_cf_max: float,
    mc_cf: float,
    q_hp_max: float,
    cop: float,
    om_hp: float,
    q_eb_max: float,
    eta_eb: float,
    om_eb: float,
    p_pv: float,
    p_elec_pv: float,
    g_cap: float,
    p_elec_grid: float,
) -> float:
    """Find optimal TES discharge power q_dis in [0, q_dis_cap] displacing heat >= threshold."""
    if q_dis_cap <= 1e-12 or demand_kw <= 1e-12:
        return 0.0

    if p_elec_pv <= p_elec_grid:
        e1_cap, p1, e2_cap, p2 = p_pv, p_elec_pv, g_cap, p_elec_grid
    else:
        e1_cap, p1, e2_cap, p2 = g_cap, p_elec_grid, p_pv, p_elec_pv

    # O(1) exact analytical path for 1D merit-order blocks (zero bisection).
    if _can_use_exact_1d_blocks(
        q_hp_max, cop, om_hp, q_eb_max, eta_eb, om_eb, e1_cap, p1, p2
    ):
        blocks = _build_1d_blocks(
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            e1_cap,
            p1,
            e2_cap,
            p2,
        )
        # First cover any unmet demand, then displace dispatched blocks from highest mc down.
        q_dis = min(q_dis_cap, base_unmet)
        rem_cap = q_dis_cap - q_dis
        if rem_cap <= 1e-12:
            return q_dis

        # Compute dispatched amount per block and walk in reverse order.
        rem_d = demand_kw
        used_blocks: list[tuple[float, float]] = []
        for mc, cap, _ in blocks:
            if rem_d <= 0.0:
                break
            take = rem_d if rem_d < cap else cap
            used_blocks.append((mc, take))
            rem_d -= take

        for mc, take in reversed(used_blocks):
            if mc >= threshold_dis:
                add = min(take, rem_cap)
                q_dis += add
                rem_cap -= add
                if rem_cap <= 1e-12:
                    break
            else:
                break
        return q_dis

    # General 2D case: fast boundary check + short bisection.
    eps = min(q_dis_cap, max(1e-3, 1e-4 * max(1.0, q_dis_cap)))
    r_full = _solve_step_lp(
        demand_kw - q_dis_cap,
        q_gas_max,
        mc_gas,
        q_cf_max,
        mc_cf,
        q_hp_max,
        cop,
        om_hp,
        q_eb_max,
        eta_eb,
        om_eb,
        p_pv,
        p_elec_pv,
        g_cap,
        p_elec_grid,
    )
    r_near = _solve_step_lp(
        demand_kw - max(0.0, q_dis_cap - eps),
        q_gas_max,
        mc_gas,
        q_cf_max,
        mc_cf,
        q_hp_max,
        cop,
        om_hp,
        q_eb_max,
        eta_eb,
        om_eb,
        p_pv,
        p_elec_pv,
        g_cap,
        p_elec_grid,
    )
    if (
        r_near[4] > 1e-9
        or (r_near[7] - r_full[7]) / max(1e-12, min(eps, q_dis_cap)) >= threshold_dis
    ):
        return q_dis_cap

    r_eps = _solve_step_lp(
        demand_kw - eps,
        q_gas_max,
        mc_gas,
        q_cf_max,
        mc_cf,
        q_hp_max,
        cop,
        om_hp,
        q_eb_max,
        eta_eb,
        om_eb,
        p_pv,
        p_elec_pv,
        g_cap,
        p_elec_grid,
    )
    if base_unmet <= 1e-9 and (base_cost_rate - r_eps[7]) / eps <= threshold_dis:
        return 0.0

    lo = 0.0
    hi = q_dis_cap
    for _ in range(8):
        mid = 0.5 * (lo + hi)
        h = min(1e-3 * max(1.0, q_dis_cap), 0.25 * (hi - lo))
        if h <= 1e-12:
            break
        rm = _solve_step_lp(
            demand_kw - mid,
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            p_pv,
            p_elec_pv,
            g_cap,
            p_elec_grid,
        )
        rm_p = _solve_step_lp(
            demand_kw - mid - h,
            q_gas_max,
            mc_gas,
            q_cf_max,
            mc_cf,
            q_hp_max,
            cop,
            om_hp,
            q_eb_max,
            eta_eb,
            om_eb,
            p_pv,
            p_elec_pv,
            g_cap,
            p_elec_grid,
        )
        if rm[4] > 1e-9 or (rm[7] - rm_p[7]) / h >= threshold_dis:
            lo = mid
        else:
            hi = mid
    return lo


def _run_tes_hybrid(
    inputs: _ValidatedInputs,
    direct_ref: _DispatchResult,
    shadow_multiplier: float,
    peak_grid_cap_kw: float | None,
    lookahead_hours: float,
) -> _DispatchResult:
    """Run forward-looking industrial TES arbitrage + hybrid merit-order dispatch."""
    n = inputs.n_steps
    dt = inputs.dt_hours
    tes = inputs.tes
    gb = inputs.gas_boiler
    eb = inputs.electric_boiler
    hp = inputs.hthp
    cf = inputs.clean_fuel
    inc_s2 = inputs.ets_cbam.include_scope2_in_carbon_price

    e_min = tes.soc_min * tes.capacity_kwh_th
    e_max = tes.soc_max * tes.capacity_kwh_th
    gamma = (1.0 - tes.standby_loss_per_hour) ** dt
    one_minus_gamma = 1.0 - gamma
    inv_cap = 1.0 / tes.capacity_kwh_th

    window_steps = max(1, int(round(lookahead_hours / dt)))
    short_window = max(1, min(window_steps // 2, int(round(12.0 / dt))))

    dis_values = [
        tes.eta_discharge * v if math.isfinite(v) else -math.inf
        for v in direct_ref.mc_avoid_th
    ]
    future_dis_long = _discounted_future_max(dis_values, gamma, window_steps)
    future_dis_short = _discounted_future_max(dis_values, gamma, short_window)

    inv_eta_gas = 1.0 / gb.eta_gas
    ef_gas_th_t = (gb.gas_co2_kg_per_kwh_fuel * inv_eta_gas) / 1000.0
    inv_eta_cf = 1.0 / cf.eta_clean_fuel
    ef_cf_th_t = (cf.clean_fuel_co2_kg_per_kwh_fuel * inv_eta_cf) / 1000.0
    inv_eta_eb = 1.0 / eb.eta_elec_boiler

    if inputs.grid_import_limit_kw is None:
        g_cap_eff = math.inf if peak_grid_cap_kw is None else peak_grid_cap_kw
    elif peak_grid_cap_kw is None:
        g_cap_eff = inputs.grid_import_limit_kw
    else:
        g_cap_eff = min(inputs.grid_import_limit_kw, peak_grid_cap_kw)

    gas_heat = [0.0] * n
    eb_heat = [0.0] * n
    hp_heat = [0.0] * n
    cf_heat = [0.0] * n
    unmet_heat = [0.0] * n
    tes_charge = [0.0] * n
    tes_discharge = [0.0] * n
    tes_energy = [0.0] * (n + 1)
    tes_soc = [0.0] * (n + 1)
    tes_losses = [0.0] * n
    eb_elec = [0.0] * n
    hp_elec = [0.0] * n
    total_elec = [0.0] * n
    grid_imp = [0.0] * n
    pv_used = [0.0] * n
    pv_surplus = [0.0] * n
    step_cost = [0.0] * n

    e_cur = tes.soc_init * tes.capacity_kwh_th
    tes_energy[0] = e_cur
    tes_soc[0] = tes.soc_init
    tank_cost_basis = 0.0

    demands = inputs.heat_demand_kw_th
    ep_list = inputs.elec_price_eur_per_kwh
    gp_list = inputs.gas_price_eur_per_kwh
    eua_list = inputs.eua_price_eur_per_tco2
    gco2_list = inputs.grid_co2_kg_per_kwh
    pv_list = inputs.pv_generation_kw
    pvx_list = inputs.pv_export_price_eur_per_kwh
    cop_list = hp.cop_series
    cfp_list = cf.price_series
    ref_cost = direct_ref.step_cost_rate
    ref_unmet = direct_ref.unmet_heat_kw
    ref_mc_up = direct_ref.mc_supply_th

    for t in range(n):
        c_eff = shadow_multiplier * eua_list[t]
        mc_gas = gp_list[t] * inv_eta_gas + gb.om_eur_per_kwh_th + ef_gas_th_t * c_eff
        mc_cf = cfp_list[t] * inv_eta_cf + cf.om_eur_per_kwh_th + ef_cf_th_t * c_eff
        p_grid = ep_list[t] + ((gco2_list[t] / 1000.0) * c_eff if inc_s2 else 0.0)
        p_pv_avail = pv_list[t]
        p_pv_mc = pvx_list[t]
        cop_t = cop_list[t]
        d_t = demands[t]

        usable_before = max(0.0, e_cur - e_min)
        loss_t = one_minus_gamma * usable_before
        e_after_decay = e_cur - loss_t
        usable_after = max(0.0, e_after_decay - e_min)
        avg_stored_cost = (
            max(0.0, tank_cost_basis / usable_after) if usable_after > 1e-12 else 0.0
        )

        fut_val = future_dis_long[t]
        fut_short = future_dis_short[t]
        threshold_ch = tes.eta_charge * max(0.0, fut_val)

        q_ch = 0.0
        q_dis = 0.0

        headroom_kwh = max(0.0, e_max - e_after_decay)
        q_ch_cap = min(tes.max_charge_kw_th, headroom_kwh / (tes.eta_charge * dt))
        mc_up_ref = ref_mc_up[t]
        can_profitably_charge = (
            q_ch_cap > 1e-12
            and math.isfinite(mc_up_ref)
            and (
                mc_up_ref < -1e-12
                or (math.isfinite(fut_val) and mc_up_ref < threshold_ch - 1e-12)
            )
        )
        cur_dis_val = dis_values[t]
        if can_profitably_charge and (
            mc_up_ref < -1e-12
            or not math.isfinite(cur_dis_val)
            or cur_dis_val < fut_val
        ):
            q_ch = _choose_tes_charge_kw(
                d_t,
                ref_cost[t],
                ref_unmet[t],
                q_ch_cap,
                threshold_ch if fut_val > 0.0 else 0.0,
                gb.max_th_kw,
                mc_gas,
                cf.max_th_kw,
                mc_cf,
                hp.max_th_kw,
                cop_t,
                hp.om_eur_per_kwh_th,
                eb.max_th_kw,
                eb.eta_elec_boiler,
                eb.om_eur_per_kwh_th,
                p_pv_avail,
                p_pv_mc,
                g_cap_eff,
                p_grid,
            )

        if q_ch <= 1e-12 and d_t > 1e-12 and usable_after > 1e-12:
            q_dis_cap = min(
                d_t,
                tes.max_discharge_kw_th,
                usable_after * tes.eta_discharge / dt,
            )
            wait_val = fut_short if math.isfinite(fut_short) else -math.inf
            dis_stored_floor = max(avg_stored_cost, wait_val)
            if q_dis_cap > 1e-12 and (
                ref_unmet[t] > 1e-12
                or (
                    math.isfinite(cur_dis_val)
                    and cur_dis_val >= dis_stored_floor - 1e-12
                )
            ):
                threshold_dis_th = max(0.0, avg_stored_cost / tes.eta_discharge)
                q_dis = _choose_tes_discharge_kw(
                    d_t,
                    ref_cost[t],
                    ref_unmet[t],
                    q_dis_cap,
                    threshold_dis_th,
                    gb.max_th_kw,
                    mc_gas,
                    cf.max_th_kw,
                    mc_cf,
                    hp.max_th_kw,
                    cop_t,
                    hp.om_eur_per_kwh_th,
                    eb.max_th_kw,
                    eb.eta_elec_boiler,
                    eb.om_eur_per_kwh_th,
                    p_pv_avail,
                    p_pv_mc,
                    g_cap_eff,
                    p_grid,
                )

        if q_ch == 0.0 and q_dis == 0.0:
            # Reuse exact direct-dispatch result without re-solving LP!
            qg = direct_ref.gas_heat_kw[t]
            qc = direct_ref.cf_heat_kw[t]
            qh = direct_ref.hp_heat_kw[t]
            qe = direct_ref.eb_heat_kw[t]
            um = direct_ref.unmet_heat_kw[t]
            gi = direct_ref.grid_import_kw[t]
            pvu = direct_ref.pv_self_consumed_kw[t]
            cost_rate = ref_cost[t]
        else:
            d_eff = d_t + q_ch - q_dis
            qg, qc, qh, qe, um, gi, pvu, cost_rate = _solve_step_lp(
                d_eff,
                gb.max_th_kw,
                mc_gas,
                cf.max_th_kw,
                mc_cf,
                hp.max_th_kw,
                cop_t,
                hp.om_eur_per_kwh_th,
                eb.max_th_kw,
                eb.eta_elec_boiler,
                eb.om_eur_per_kwh_th,
                p_pv_avail,
                p_pv_mc,
                g_cap_eff,
                p_grid,
            )

        e_next = (
            e_after_decay
            + tes.eta_charge * q_ch * dt
            - (q_dis * dt / tes.eta_discharge)
        )
        if e_next < e_min:
            e_next = e_min
        elif e_next > e_max:
            e_next = e_max

        if q_ch > 0.0:
            inc_cost = (cost_rate - ref_cost[t]) * dt
            tank_cost_basis = max(0.0, tank_cost_basis + inc_cost)
        elif q_dis > 0.0 and usable_after > 1e-12:
            rem_ratio = max(0.0, e_next - e_min) / usable_after
            tank_cost_basis *= rem_ratio

        gas_heat[t] = qg
        cf_heat[t] = qc
        hp_heat[t] = qh
        eb_heat[t] = qe
        unmet_heat[t] = um
        tes_charge[t] = q_ch
        tes_discharge[t] = q_dis
        tes_losses[t] = loss_t
        tes_energy[t + 1] = e_next
        tes_soc[t + 1] = e_next * inv_cap
        h_el = qh / cop_t if qh > 0.0 else 0.0
        e_el = qe * inv_eta_eb if qe > 0.0 else 0.0
        hp_elec[t] = h_el
        eb_elec[t] = e_el
        total_elec[t] = h_el + e_el
        grid_imp[t] = gi
        pv_used[t] = pvu
        pv_surplus[t] = max(0.0, p_pv_avail - pvu)
        step_cost[t] = cost_rate
        e_cur = e_next

    return _assemble_dispatch(
        inputs=inputs,
        strategy="hybrid_tes",
        shadow_multiplier=shadow_multiplier,
        peak_grid_cap_kw=peak_grid_cap_kw,
        gas_heat=gas_heat,
        eb_heat=eb_heat,
        hp_heat=hp_heat,
        cf_heat=cf_heat,
        unmet_heat=unmet_heat,
        tes_charge=tes_charge,
        tes_discharge=tes_discharge,
        tes_energy=tes_energy,
        tes_soc=tes_soc,
        tes_standby_loss=tes_losses,
        eb_elec=eb_elec,
        hp_elec=hp_elec,
        total_elec=total_elec,
        grid_imp=grid_imp,
        pv_used=pv_used,
        pv_surplus=pv_surplus,
        step_cost_rate=step_cost,
        mc_supply=direct_ref.mc_supply_th,
        mc_avoid=direct_ref.mc_avoid_th,
    )


def _is_better_dispatch(cand: _DispatchResult, best: _DispatchResult) -> bool:
    """Return True if ``cand`` improves on ``best`` lexicographically.

    Minimizes unmet thermal demand first, then total compliance-adjusted cost.
    """
    unmet_tol = _tol(max(1.0, best.unmet_heat_kwh, cand.unmet_heat_kwh))
    if cand.unmet_heat_kwh < best.unmet_heat_kwh - unmet_tol:
        return True
    if cand.unmet_heat_kwh > best.unmet_heat_kwh + unmet_tol:
        return False
    cost_tol = _tol(max(1.0, abs(best.total_cost_eur), abs(cand.total_cost_eur)))
    return cand.total_cost_eur < best.total_cost_eur - cost_tol


def _optimize_for_shadow_and_cap(
    inputs: _ValidatedInputs,
    shadow_multiplier: float,
    peak_grid_cap_kw: float | None,
) -> _DispatchResult:
    """Evaluate direct hybrid (and TES hybrid if enabled) and return the best one."""
    need_tes = inputs.tes.enabled and (
        inputs.tes.max_charge_kw_th > 0.0 or inputs.tes.max_discharge_kw_th > 0.0
    )
    direct = _run_direct_hybrid(
        inputs,
        shadow_multiplier,
        peak_grid_cap_kw,
        compute_marginals=need_tes,
    )
    best = direct
    if need_tes:
        horizons = (24.0, 72.0) if inputs.n_steps <= 9000 else (24.0,)
        for h_hours in horizons:
            cand = _run_tes_hybrid(
                inputs,
                direct,
                shadow_multiplier,
                peak_grid_cap_kw,
                h_hours,
            )
            if _is_better_dispatch(cand, best):
                best = cand
    return best


def _optimize_dispatch(
    inputs: _ValidatedInputs,
    baseline: _DispatchResult,
) -> _DispatchResult:
    """Co-optimize hybrid fuel switching, TES, demand-charge peak cap, and CBAM kink."""
    ets = inputs.ets_cbam

    def _best_over_caps(alpha: float) -> _DispatchResult:
        unconstrained = _optimize_for_shadow_and_cap(inputs, alpha, None)
        best_c = unconstrained
        if (
            inputs.demand_charge_eur_per_kw > 0.0
            and unconstrained.peak_grid_import_kw > 1e-9
        ):
            p_raw = unconstrained.peak_grid_import_kw
            for frac in (0.0, 0.25, 0.5, 0.75):
                cand = _optimize_for_shadow_and_cap(inputs, alpha, p_raw * frac)
                if _is_better_dispatch(cand, best_c):
                    best_c = cand
        return best_c

    best = _best_over_caps(1.0)

    # Handle non-refundable free-allocation kink (covered < free_allocation at alpha=1.0).
    if (
        not ets.tradeable_free_allocation
        and ets.free_allocation_tco2 > 0.0
        and best.covered_emissions_tco2 < ets.free_allocation_tco2
    ):
        cand_zero = _best_over_caps(0.0)
        if _is_better_dispatch(cand_zero, best):
            best = cand_zero

        if cand_zero.covered_emissions_tco2 > ets.free_allocation_tco2:
            lo = 0.0
            hi = 1.0
            iters = 10 if inputs.n_steps <= 9000 else 6
            for _ in range(iters):
                mid = 0.5 * (lo + hi)
                cand_mid = _best_over_caps(mid)
                if _is_better_dispatch(cand_mid, best):
                    best = cand_mid
                if cand_mid.covered_emissions_tco2 > ets.free_allocation_tco2:
                    lo = mid
                else:
                    hi = mid

    # Dominance guarantee: gas-only baseline is always a valid feasible fallback
    # when baseline serves strictly more demand, or equal demand at lower cost.
    baseline_unmet_tol = _tol(max(1.0, best.unmet_heat_kwh, baseline.unmet_heat_kwh))
    if baseline.unmet_heat_kwh < best.unmet_heat_kwh - baseline_unmet_tol or (
        baseline.unmet_heat_kwh <= best.unmet_heat_kwh + baseline_unmet_tol
        and baseline.total_cost_eur < best.total_cost_eur
    ):
        return _DispatchResult(
            strategy="baseline_fallback",
            shadow_multiplier=0.0,
            peak_grid_cap_kw=0.0,
            gas_heat_kw=baseline.gas_heat_kw,
            eb_heat_kw=baseline.eb_heat_kw,
            hp_heat_kw=baseline.hp_heat_kw,
            cf_heat_kw=baseline.cf_heat_kw,
            unmet_heat_kw=baseline.unmet_heat_kw,
            tes_charge_kw=baseline.tes_charge_kw,
            tes_discharge_kw=baseline.tes_discharge_kw,
            tes_energy_kwh=baseline.tes_energy_kwh,
            tes_soc=baseline.tes_soc,
            tes_standby_loss_kwh=baseline.tes_standby_loss_kwh,
            eb_elec_kw=baseline.eb_elec_kw,
            hp_elec_kw=baseline.hp_elec_kw,
            total_elec_kw=baseline.total_elec_kw,
            grid_import_kw=baseline.grid_import_kw,
            pv_self_consumed_kw=baseline.pv_self_consumed_kw,
            pv_surplus_kw=baseline.pv_surplus_kw,
            gas_fuel_kwh=baseline.gas_fuel_kwh,
            clean_fuel_kwh=baseline.clean_fuel_kwh,
            scope1_kg=baseline.scope1_kg,
            scope2_kg=baseline.scope2_kg,
            fuel_cost_eur=baseline.fuel_cost_eur,
            grid_import_cost_eur=baseline.grid_import_cost_eur,
            pv_export_revenue_eur=baseline.pv_export_revenue_eur,
            elec_cost_eur=baseline.elec_cost_eur,
            om_cost_eur=baseline.om_cost_eur,
            demand_charge_eur=baseline.demand_charge_eur,
            energy_om_cost_eur=baseline.energy_om_cost_eur,
            gross_carbon_cost_eur=baseline.gross_carbon_cost_eur,
            free_allocation_credit_eur=baseline.free_allocation_credit_eur,
            net_carbon_cost_eur=baseline.net_carbon_cost_eur,
            total_cost_eur=baseline.total_cost_eur,
            scope1_tco2=baseline.scope1_tco2,
            scope2_tco2=baseline.scope2_tco2,
            total_emissions_tco2=baseline.total_emissions_tco2,
            covered_emissions_tco2=baseline.covered_emissions_tco2,
            chargeable_emissions_tco2=baseline.chargeable_emissions_tco2,
            surplus_free_allowances_tco2=baseline.surplus_free_allowances_tco2,
            peak_grid_import_kw=baseline.peak_grid_import_kw,
            unmet_heat_kwh=baseline.unmet_heat_kwh,
            step_cost_rate=baseline.step_cost_rate,
            mc_supply_th=baseline.mc_supply_th,
            mc_avoid_th=baseline.mc_avoid_th,
        )
    return best


# ---------------------------------------------------------------------------
# Input validation & parsing
# ---------------------------------------------------------------------------
def _parse_inputs(params: Mapping[str, object]) -> _ValidatedInputs:
    _require_mapping(params, "params")

    if "heat_demand_kw_th" not in params:
        raise ValueError("'heat_demand_kw_th' is required")
    raw_demand = params["heat_demand_kw_th"]
    if (
        isinstance(raw_demand, (str, bytes, bool))
        or not isinstance(raw_demand, Sequence)
        or len(raw_demand) == 0
    ):
        raise ValueError("'heat_demand_kw_th' must be a non-empty sequence of numbers")
    n_steps = len(raw_demand)
    heat_demand = _require_series(raw_demand, "heat_demand_kw_th", n_steps)

    dt_hours = _require_positive(params.get("dt_hours", 1.0), "dt_hours")

    if "electricity_price_eur_per_kwh" not in params:
        raise ValueError("'electricity_price_eur_per_kwh' is required")
    elec_price = _require_series(
        params["electricity_price_eur_per_kwh"],
        "electricity_price_eur_per_kwh",
        n_steps,
        allow_negative=True,
    )

    if "gas_price_eur_per_kwh" not in params:
        raise ValueError("'gas_price_eur_per_kwh' is required")
    gas_price = _require_series(
        params["gas_price_eur_per_kwh"],
        "gas_price_eur_per_kwh",
        n_steps,
    )

    eua_price = _require_series(
        params.get("eua_price_eur_per_tco2", 0.0),
        "eua_price_eur_per_tco2",
        n_steps,
    )
    grid_co2 = _require_series(
        params.get("grid_co2_kg_per_kwh", _DEFAULT_GRID_CO2_KG_PER_KWH),
        "grid_co2_kg_per_kwh",
        n_steps,
    )
    pv_gen = _require_series(
        params.get("pv_generation_kw", 0.0),
        "pv_generation_kw",
        n_steps,
    )
    pv_export = _require_series(
        params.get("pv_export_price_eur_per_kwh", 0.0),
        "pv_export_price_eur_per_kwh",
        n_steps,
    )

    raw_grid_limit = params.get("grid_import_limit_kw")
    grid_import_limit_kw: float | None = (
        None
        if raw_grid_limit is None
        else _require_non_negative(raw_grid_limit, "grid_import_limit_kw")
    )
    demand_charge = _require_non_negative(
        params.get("demand_charge_eur_per_kw", 0.0), "demand_charge_eur_per_kw"
    )

    if "gas_boiler" not in params:
        raise ValueError("'gas_boiler' configuration is required")
    gb_raw = _require_mapping(params["gas_boiler"], "gas_boiler")
    if "max_th_kw" not in gb_raw:
        raise ValueError("'gas_boiler.max_th_kw' is required")
    gas_boiler = _GasBoilerConfig(
        max_th_kw=_require_non_negative(gb_raw["max_th_kw"], "gas_boiler.max_th_kw"),
        eta_gas=_require_efficiency(
            gb_raw.get("eta_gas", _DEFAULT_ETA_GAS), "gas_boiler.eta_gas"
        ),
        gas_co2_kg_per_kwh_fuel=_require_non_negative(
            gb_raw.get("gas_co2_kg_per_kwh_fuel", _DEFAULT_GAS_CO2_KG_PER_KWH_FUEL),
            "gas_boiler.gas_co2_kg_per_kwh_fuel",
        ),
        om_eur_per_kwh_th=_require_non_negative(
            gb_raw.get("om_eur_per_kwh_th", 0.0), "gas_boiler.om_eur_per_kwh_th"
        ),
    )

    eb_raw_obj = params.get("electric_boiler")
    if eb_raw_obj is None:
        electric_boiler = _ElectricBoilerConfig(0.0, _DEFAULT_ETA_ELEC_BOILER, 0.0)
    else:
        eb_raw = _require_mapping(eb_raw_obj, "electric_boiler")
        electric_boiler = _ElectricBoilerConfig(
            max_th_kw=_require_non_negative(
                eb_raw.get("max_th_kw", 0.0), "electric_boiler.max_th_kw"
            ),
            eta_elec_boiler=_require_efficiency(
                eb_raw.get("eta_elec_boiler", _DEFAULT_ETA_ELEC_BOILER),
                "electric_boiler.eta_elec_boiler",
            ),
            om_eur_per_kwh_th=_require_non_negative(
                eb_raw.get("om_eur_per_kwh_th", 0.0),
                "electric_boiler.om_eur_per_kwh_th",
            ),
        )

    hp_raw_obj = params.get("hthp")
    if hp_raw_obj is None:
        hthp = _HTHPConfig(0.0, [_DEFAULT_COP_HTHP] * n_steps, 0.0)
    else:
        hp_raw = _require_mapping(hp_raw_obj, "hthp")
        cop_series = _require_series(
            hp_raw.get("cop_hthp", _DEFAULT_COP_HTHP),
            "hthp.cop_hthp",
            n_steps,
            min_value=1.0,
        )
        hthp = _HTHPConfig(
            max_th_kw=_require_non_negative(
                hp_raw.get("max_th_kw", 0.0), "hthp.max_th_kw"
            ),
            cop_series=cop_series,
            om_eur_per_kwh_th=_require_non_negative(
                hp_raw.get("om_eur_per_kwh_th", 0.0), "hthp.om_eur_per_kwh_th"
            ),
        )

    cf_raw_obj = params.get("clean_fuel_burner")
    if cf_raw_obj is None:
        clean_fuel = _CleanFuelConfig(
            max_th_kw=0.0,
            eta_clean_fuel=_DEFAULT_ETA_CLEAN_FUEL,
            clean_fuel_co2_kg_per_kwh_fuel=_DEFAULT_CLEAN_FUEL_CO2_KG_PER_KWH_FUEL,
            price_series=[_DEFAULT_CLEAN_FUEL_EUR_PER_KWH] * n_steps,
            om_eur_per_kwh_th=0.0,
            fuel_name="green_h2",
        )
    else:
        cf_raw = _require_mapping(cf_raw_obj, "clean_fuel_burner")
        cf_prices = _require_series(
            cf_raw.get("clean_fuel_eur_per_kwh", _DEFAULT_CLEAN_FUEL_EUR_PER_KWH),
            "clean_fuel_burner.clean_fuel_eur_per_kwh",
            n_steps,
        )
        fuel_name_obj = cf_raw.get("fuel_name", "green_h2")
        if not isinstance(fuel_name_obj, str) or not fuel_name_obj.strip():
            raise ValueError("'clean_fuel_burner.fuel_name' must be a non-empty string")
        clean_fuel = _CleanFuelConfig(
            max_th_kw=_require_non_negative(
                cf_raw.get("max_th_kw", 0.0), "clean_fuel_burner.max_th_kw"
            ),
            eta_clean_fuel=_require_efficiency(
                cf_raw.get("eta_clean_fuel", _DEFAULT_ETA_CLEAN_FUEL),
                "clean_fuel_burner.eta_clean_fuel",
            ),
            clean_fuel_co2_kg_per_kwh_fuel=_require_non_negative(
                cf_raw.get(
                    "clean_fuel_co2_kg_per_kwh_fuel",
                    _DEFAULT_CLEAN_FUEL_CO2_KG_PER_KWH_FUEL,
                ),
                "clean_fuel_burner.clean_fuel_co2_kg_per_kwh_fuel",
            ),
            price_series=cf_prices,
            om_eur_per_kwh_th=_require_non_negative(
                cf_raw.get("om_eur_per_kwh_th", 0.0),
                "clean_fuel_burner.om_eur_per_kwh_th",
            ),
            fuel_name=fuel_name_obj.strip(),
        )

    tes_raw_obj = params.get("tes")
    if tes_raw_obj is None:
        tes = _TESConfig(
            capacity_kwh_th=0.0,
            max_charge_kw_th=0.0,
            max_discharge_kw_th=0.0,
            eta_charge=_DEFAULT_TES_ETA_CHARGE,
            eta_discharge=_DEFAULT_TES_ETA_DISCHARGE,
            standby_loss_per_hour=_DEFAULT_TES_STANDBY_LOSS_PER_HOUR,
            soc_min=_DEFAULT_TES_SOC_MIN,
            soc_max=_DEFAULT_TES_SOC_MAX,
            soc_init=_DEFAULT_TES_SOC_INIT,
        )
    else:
        tes_raw = _require_mapping(tes_raw_obj, "tes")
        cap = _require_non_negative(
            tes_raw.get("capacity_kwh_th", 0.0), "tes.capacity_kwh_th"
        )
        max_ch = _require_non_negative(
            tes_raw.get("max_charge_kw_th", 0.0), "tes.max_charge_kw_th"
        )
        max_dis = _require_non_negative(
            tes_raw.get("max_discharge_kw_th", 0.0), "tes.max_discharge_kw_th"
        )
        eta_ch = _require_efficiency(
            tes_raw.get("eta_charge", _DEFAULT_TES_ETA_CHARGE), "tes.eta_charge"
        )
        eta_dis = _require_efficiency(
            tes_raw.get("eta_discharge", _DEFAULT_TES_ETA_DISCHARGE),
            "tes.eta_discharge",
        )
        standby = _require_non_negative(
            tes_raw.get("standby_loss_per_hour", _DEFAULT_TES_STANDBY_LOSS_PER_HOUR),
            "tes.standby_loss_per_hour",
        )
        if standby >= 1.0:
            raise ValueError(
                f"'tes.standby_loss_per_hour' must be in [0, 1), got {standby}"
            )
        soc_min = _require_non_negative(
            tes_raw.get("soc_min", _DEFAULT_TES_SOC_MIN), "tes.soc_min"
        )
        soc_max = _require_non_negative(
            tes_raw.get("soc_max", _DEFAULT_TES_SOC_MAX), "tes.soc_max"
        )
        soc_init = _require_non_negative(
            tes_raw.get("soc_init", _DEFAULT_TES_SOC_INIT), "tes.soc_init"
        )
        if soc_max > 1.0:
            raise ValueError(f"'tes.soc_max' must be <= 1.0, got {soc_max}")
        if soc_min > soc_max:
            raise ValueError(
                f"'tes.soc_min' ({soc_min}) must be <= 'tes.soc_max' ({soc_max})"
            )
        if soc_init < soc_min or soc_init > soc_max:
            raise ValueError(
                f"'tes.soc_init' ({soc_init}) must be within "
                f"[soc_min={soc_min}, soc_max={soc_max}]"
            )
        tes = _TESConfig(
            capacity_kwh_th=cap,
            max_charge_kw_th=max_ch,
            max_discharge_kw_th=max_dis,
            eta_charge=eta_ch,
            eta_discharge=eta_dis,
            standby_loss_per_hour=standby,
            soc_min=soc_min,
            soc_max=soc_max,
            soc_init=soc_init,
        )

    ets_raw_obj = params.get("ets_cbam")
    if ets_raw_obj is None:
        ets_raw: Mapping[str, object] = {}
    else:
        ets_raw = _require_mapping(ets_raw_obj, "ets_cbam")

    year_obj = ets_raw.get("year", 2026)
    if isinstance(year_obj, bool) or not isinstance(year_obj, int):
        raise ValueError(
            f"'ets_cbam.year' must be an integer, got {type(year_obj).__name__}"
        )
    phase_in = cbam_phase_in_factor(year_obj)
    prod_tonnes = _require_non_negative(
        ets_raw.get("production_tonnes", 0.0), "ets_cbam.production_tonnes"
    )
    benchmark = _require_non_negative(
        ets_raw.get("benchmark_tco2_per_tonne", 0.0),
        "ets_cbam.benchmark_tco2_per_tonne",
    )
    inc_s2 = _require_bool(
        ets_raw.get("include_scope2_in_carbon_price", False),
        "ets_cbam.include_scope2_in_carbon_price",
    )
    tradeable = _require_bool(
        ets_raw.get("tradeable_free_allocation", False),
        "ets_cbam.tradeable_free_allocation",
    )
    free_alloc_tco2 = prod_tonnes * benchmark * (1.0 - phase_in)
    ets_cbam = _ETSCBAMConfig(
        year=year_obj,
        production_tonnes=prod_tonnes,
        benchmark_tco2_per_tonne=benchmark,
        include_scope2_in_carbon_price=inc_s2,
        tradeable_free_allocation=tradeable,
        cbam_phase_in_factor=phase_in,
        free_allocation_tco2=free_alloc_tco2,
    )

    include_timeseries = _require_bool(
        params.get("include_timeseries", True), "include_timeseries"
    )

    return _ValidatedInputs(
        n_steps=n_steps,
        dt_hours=dt_hours,
        heat_demand_kw_th=heat_demand,
        elec_price_eur_per_kwh=elec_price,
        gas_price_eur_per_kwh=gas_price,
        eua_price_eur_per_tco2=eua_price,
        grid_co2_kg_per_kwh=grid_co2,
        pv_generation_kw=pv_gen,
        pv_export_price_eur_per_kwh=pv_export,
        grid_import_limit_kw=grid_import_limit_kw,
        demand_charge_eur_per_kw=demand_charge,
        gas_boiler=gas_boiler,
        electric_boiler=electric_boiler,
        hthp=hthp,
        clean_fuel=clean_fuel,
        tes=tes,
        ets_cbam=ets_cbam,
        include_timeseries=include_timeseries,
    )


# ---------------------------------------------------------------------------
# Output builders: MACC, switching-price summary, conservation check
# ---------------------------------------------------------------------------
def _ets_dict_from_dispatch(
    inputs: _ValidatedInputs,
    res: _DispatchResult,
) -> dict[str, Any]:
    ets = inputs.ets_cbam
    prod = ets.production_tonnes
    see_covered: float | None = (
        res.covered_emissions_tco2 / prod if prod > 0.0 else None
    )
    see_s1: float | None = res.scope1_tco2 / prod if prod > 0.0 else None
    see_s12: float | None = res.total_emissions_tco2 / prod if prod > 0.0 else None
    return {
        "year": ets.year,
        "cbam_phase_in_factor": ets.cbam_phase_in_factor,
        "free_allocation_factor": 1.0 - ets.cbam_phase_in_factor,
        "include_scope2_in_carbon_price": ets.include_scope2_in_carbon_price,
        "tradeable_free_allocation": ets.tradeable_free_allocation,
        "production_tonnes": prod,
        "benchmark_tco2_per_tonne": ets.benchmark_tco2_per_tonne,
        "scope1_emissions_tco2": res.scope1_tco2,
        "scope2_emissions_tco2": res.scope2_tco2,
        "total_emissions_tco2": res.total_emissions_tco2,
        "covered_emissions_tco2": res.covered_emissions_tco2,
        "free_allocation_tco2": ets.free_allocation_tco2,
        "chargeable_emissions_tco2": res.chargeable_emissions_tco2,
        "surplus_free_allowances_tco2": res.surplus_free_allowances_tco2,
        "gross_carbon_cost_eur": res.gross_carbon_cost_eur,
        "free_allocation_credit_eur": res.free_allocation_credit_eur,
        "net_carbon_cost_eur": res.net_carbon_cost_eur,
        "specific_embedded_emissions_tco2_per_tonne": see_covered,
        "see_scope1_tco2_per_tonne": see_s1,
        "see_scope12_tco2_per_tonne": see_s12,
    }


def _build_macc_curve(
    inputs: _ValidatedInputs,
    hybrid: _DispatchResult,
) -> list[dict[str, Any]]:
    """Build per-technology Marginal Abatement Cost Curve (MACC) sorted by MAC."""
    dt = inputs.dt_hours
    gb = inputs.gas_boiler
    eb = inputs.electric_boiler
    hp = inputs.hthp
    cf = inputs.clean_fuel
    inc_s2 = inputs.ets_cbam.include_scope2_in_carbon_price

    inv_eta_gas = 1.0 / gb.eta_gas
    ef_gas_th_t = (gb.gas_co2_kg_per_kwh_fuel * inv_eta_gas) / 1000.0
    inv_eta_cf = 1.0 / cf.eta_clean_fuel
    ef_cf_th_t = (cf.clean_fuel_co2_kg_per_kwh_fuel * inv_eta_cf) / 1000.0

    hp_heat_terms: list[float] = []
    hp_delta_cost_terms: list[float] = []
    hp_abate_terms: list[float] = []

    eb_heat_terms: list[float] = []
    eb_delta_cost_terms: list[float] = []
    eb_abate_terms: list[float] = []

    cf_heat_terms: list[float] = []
    cf_delta_cost_terms: list[float] = []
    cf_abate_terms: list[float] = []

    for t in range(inputs.n_steps):
        gas_mc_ex = inputs.gas_price_eur_per_kwh[t] * inv_eta_gas + gb.om_eur_per_kwh_th
        tot_el = hybrid.total_elec_kw[t]
        if tot_el > 1e-12:
            step_elec_cost_rate = (
                hybrid.grid_import_kw[t] * inputs.elec_price_eur_per_kwh[t]
                + hybrid.pv_self_consumed_kw[t] * inputs.pv_export_price_eur_per_kwh[t]
            )
            avg_elec_price_t = step_elec_cost_rate / tot_el
            avg_elec_ef_t = (
                (hybrid.grid_import_kw[t] * inputs.grid_co2_kg_per_kwh[t] / tot_el)
                / 1000.0
                if inc_s2
                else 0.0
            )
        else:
            avg_elec_price_t = 0.0
            avg_elec_ef_t = 0.0

        qh = hybrid.hp_heat_kw[t]
        if qh > 0.0:
            q_kwh = qh * dt
            el_kwh = hybrid.hp_elec_kw[t] * dt
            hp_cost = el_kwh * avg_elec_price_t + q_kwh * hp.om_eur_per_kwh_th
            hp_heat_terms.append(q_kwh)
            hp_delta_cost_terms.append(hp_cost - q_kwh * gas_mc_ex)
            hp_abate_terms.append(q_kwh * ef_gas_th_t - el_kwh * avg_elec_ef_t)

        qe = hybrid.eb_heat_kw[t]
        if qe > 0.0:
            q_kwh = qe * dt
            el_kwh = hybrid.eb_elec_kw[t] * dt
            eb_cost = el_kwh * avg_elec_price_t + q_kwh * eb.om_eur_per_kwh_th
            eb_heat_terms.append(q_kwh)
            eb_delta_cost_terms.append(eb_cost - q_kwh * gas_mc_ex)
            eb_abate_terms.append(q_kwh * ef_gas_th_t - el_kwh * avg_elec_ef_t)

        qc = hybrid.cf_heat_kw[t]
        if qc > 0.0:
            q_kwh = qc * dt
            cf_cost = (
                q_kwh * inv_eta_cf * cf.price_series[t] + q_kwh * cf.om_eur_per_kwh_th
            )
            cf_heat_terms.append(q_kwh)
            cf_delta_cost_terms.append(cf_cost - q_kwh * gas_mc_ex)
            cf_abate_terms.append(q_kwh * (ef_gas_th_t - ef_cf_th_t))

    raw_rows: list[tuple[str, list[float], list[float], list[float]]] = [
        ("hthp", hp_heat_terms, hp_delta_cost_terms, hp_abate_terms),
        ("electric_boiler", eb_heat_terms, eb_delta_cost_terms, eb_abate_terms),
        (cf.fuel_name, cf_heat_terms, cf_delta_cost_terms, cf_abate_terms),
    ]

    entries: list[dict[str, Any]] = []
    for name, h_terms, c_terms, a_terms in raw_rows:
        heat_kwh = math.fsum(h_terms)
        if heat_kwh <= 1e-12:
            continue
        delta_cost = math.fsum(c_terms)
        abate = math.fsum(a_terms)
        mac: float | None = delta_cost / abate if abate > 1e-12 else None
        entries.append(
            {
                "technology": name,
                "dispatched_heat_kwh_th": heat_kwh,
                "incremental_energy_om_cost_eur": delta_cost,
                "abatement_tco2": abate,
                "mac_ex_carbon_eur_per_tco2": mac,
            }
        )

    entries.sort(
        key=lambda row: (
            row["mac_ex_carbon_eur_per_tco2"] is None,
            row["mac_ex_carbon_eur_per_tco2"]
            if row["mac_ex_carbon_eur_per_tco2"] is not None
            else math.inf,
        )
    )
    cum = 0.0
    for row in entries:
        ab = float(row["abatement_tco2"])
        if ab > 0.0:
            cum += ab
        row["cumulative_abatement_tco2"] = cum
    return entries


def _compute_csp_series_and_summary(
    inputs: _ValidatedInputs,
) -> tuple[dict[str, Any], list[float | None], list[float | None], list[float | None]]:
    """Compute per-step and summary carbon switching prices under Scope 1 & Scope 1+2."""
    n = inputs.n_steps
    gb = inputs.gas_boiler
    eb = inputs.electric_boiler
    hp = inputs.hthp
    cf = inputs.clean_fuel
    inc_s2 = inputs.ets_cbam.include_scope2_in_carbon_price

    inv_eta_gas = 1.0 / gb.eta_gas
    ef_gas_th = gb.gas_co2_kg_per_kwh_fuel * inv_eta_gas
    inv_eta_eb = 1.0 / eb.eta_elec_boiler
    inv_eta_cf = 1.0 / cf.eta_clean_fuel
    ef_cf_th = cf.clean_fuel_co2_kg_per_kwh_fuel * inv_eta_cf

    eb_s1: list[float | None] = [None] * n
    eb_s12: list[float | None] = [None] * n
    hp_s1: list[float | None] = [None] * n
    hp_s12: list[float | None] = [None] * n
    cf_all: list[float | None] = [None] * n

    for t in range(n):
        mc_gas_ex = inputs.gas_price_eur_per_kwh[t] * inv_eta_gas + gb.om_eur_per_kwh_th
        ep = inputs.elec_price_eur_per_kwh[t]
        gco2 = inputs.grid_co2_kg_per_kwh[t]
        cop_t = hp.cop_series[t]

        mc_eb_ex = ep * inv_eta_eb + eb.om_eur_per_kwh_th
        mc_hp_ex = ep / cop_t + hp.om_eur_per_kwh_th
        mc_cf_ex = cf.price_series[t] * inv_eta_cf + cf.om_eur_per_kwh_th

        eb_s1[t] = _single_switching_price(mc_eb_ex, mc_gas_ex, 0.0, ef_gas_th)
        eb_s12[t] = _single_switching_price(
            mc_eb_ex, mc_gas_ex, gco2 * inv_eta_eb, ef_gas_th
        )
        hp_s1[t] = _single_switching_price(mc_hp_ex, mc_gas_ex, 0.0, ef_gas_th)
        hp_s12[t] = _single_switching_price(
            mc_hp_ex, mc_gas_ex, gco2 / cop_t, ef_gas_th
        )
        cf_all[t] = _single_switching_price(mc_cf_ex, mc_gas_ex, ef_cf_th, ef_gas_th)

    def _summarize(series: list[float | None]) -> dict[str, Any]:
        valid = [v for v in series if v is not None]
        if not valid:
            return {
                "abating_step_count": 0,
                "abating_step_share": 0.0,
                "min_eur_per_tco2": None,
                "mean_eur_per_tco2": None,
                "max_eur_per_tco2": None,
                "favorable_step_share": 0.0,
            }
        favorable = 0
        for v, eua in zip(series, inputs.eua_price_eur_per_tco2, strict=True):
            if v is not None and eua >= v:
                favorable += 1
        return {
            "abating_step_count": len(valid),
            "abating_step_share": len(valid) / n,
            "min_eur_per_tco2": min(valid),
            "mean_eur_per_tco2": math.fsum(valid) / len(valid),
            "max_eur_per_tco2": max(valid),
            "favorable_step_share": favorable / n,
        }

    summary = {
        "scope1_only": {
            "electric_boiler": _summarize(eb_s1),
            "hthp": _summarize(hp_s1),
            "clean_fuel_burner": _summarize(cf_all),
        },
        "scope1_and_2": {
            "electric_boiler": _summarize(eb_s12),
            "hthp": _summarize(hp_s12),
            "clean_fuel_burner": _summarize(cf_all),
        },
    }
    active_eb = eb_s12 if inc_s2 else eb_s1
    active_hp = hp_s12 if inc_s2 else hp_s1
    return summary, active_eb, active_hp, cf_all


def _verify_conservation(
    inputs: _ValidatedInputs,
    hybrid: _DispatchResult,
) -> dict[str, Any]:
    """Compute exact per-step and aggregate conservation residuals."""
    dt = inputs.dt_hours
    tes = inputs.tes
    gb = inputs.gas_boiler
    cf = inputs.clean_fuel

    max_th_err = 0.0
    max_el_err = 0.0
    max_tes_step_err = 0.0
    max_demand = max(inputs.heat_demand_kw_th) if inputs.heat_demand_kw_th else 0.0
    max_el_scale = max(
        max(hybrid.total_elec_kw, default=0.0),
        max(inputs.pv_generation_kw, default=0.0),
    )

    for t in range(inputs.n_steps):
        th_lhs = (
            hybrid.gas_heat_kw[t]
            + hybrid.eb_heat_kw[t]
            + hybrid.hp_heat_kw[t]
            + hybrid.cf_heat_kw[t]
            + hybrid.tes_discharge_kw[t]
            + hybrid.unmet_heat_kw[t]
        )
        th_rhs = inputs.heat_demand_kw_th[t] + hybrid.tes_charge_kw[t]
        th_err = abs(th_lhs - th_rhs)
        if th_err > max_th_err:
            max_th_err = th_err

        el_err = max(
            abs(
                hybrid.total_elec_kw[t]
                - (hybrid.grid_import_kw[t] + hybrid.pv_self_consumed_kw[t])
            ),
            abs(
                inputs.pv_generation_kw[t]
                - (hybrid.pv_self_consumed_kw[t] + hybrid.pv_surplus_kw[t])
            ),
        )
        if el_err > max_el_err:
            max_el_err = el_err

        if tes.enabled:
            expected_next = (
                hybrid.tes_energy_kwh[t]
                - hybrid.tes_standby_loss_kwh[t]
                + tes.eta_charge * hybrid.tes_charge_kw[t] * dt
                - (hybrid.tes_discharge_kw[t] * dt / tes.eta_discharge)
            )
            tes_err = abs(hybrid.tes_energy_kwh[t + 1] - expected_next)
            if tes_err > max_tes_step_err:
                max_tes_step_err = tes_err

    tes_charge_kwh = math.fsum(q * dt for q in hybrid.tes_charge_kw)
    tes_discharge_kwh = math.fsum(q * dt for q in hybrid.tes_discharge_kw)
    tes_standby_kwh = math.fsum(hybrid.tes_standby_loss_kwh)
    tes_charge_loss_kwh = math.fsum(
        (1.0 - tes.eta_charge) * q * dt for q in hybrid.tes_charge_kw
    )
    tes_discharge_loss_kwh = math.fsum(
        (1.0 / tes.eta_discharge - 1.0) * q * dt for q in hybrid.tes_discharge_kw
    )
    delta_e = hybrid.tes_energy_kwh[-1] - hybrid.tes_energy_kwh[0]
    tes_agg_err = abs(
        (tes_charge_kwh - tes_discharge_kwh)
        - (delta_e + tes_standby_kwh + tes_charge_loss_kwh + tes_discharge_loss_kwh)
    )

    total_gas_fuel = math.fsum(hybrid.gas_fuel_kwh)
    total_cf_fuel = math.fsum(hybrid.clean_fuel_kwh)
    recomputed_s1 = (
        total_gas_fuel * gb.gas_co2_kg_per_kwh_fuel
        + total_cf_fuel * cf.clean_fuel_co2_kg_per_kwh_fuel
    ) / 1000.0
    emissions_err = abs(hybrid.scope1_tco2 - recomputed_s1)

    all_balanced = (
        max_th_err <= _tol(max(1.0, max_demand, tes.max_charge_kw_th))
        and max_el_err <= _tol(max(1.0, max_el_scale))
        and max_tes_step_err <= _tol(max(1.0, tes.capacity_kwh_th))
        and tes_agg_err <= _tol(max(1.0, tes.capacity_kwh_th, tes_charge_kwh))
        and emissions_err <= _tol(max(1.0, hybrid.scope1_tco2))
    )

    return {
        "max_thermal_balance_error_kw_th": max_th_err,
        "max_electrical_balance_error_kw": max_el_err,
        "max_tes_step_error_kwh_th": max_tes_step_err,
        "tes_energy_balance_error_kwh_th": tes_agg_err,
        "fuel_emissions_balance_error_tco2": emissions_err,
        "all_balanced": all_balanced,
    }


# ---------------------------------------------------------------------------
# Public API 4: Main Industrial Hybrid Fuel-Switching Simulation Engine
# ---------------------------------------------------------------------------
def simulate_industrial_fuel_switching(
    params: Mapping[str, object],
) -> dict[str, Any]:
    """Run hybrid industrial process-heat fuel-switching & EU ETS/CBAM dispatch.

    Compares a natural-gas-boiler-only baseline against optimal hybrid dispatch
    across electric boiler, high-temperature heat pump (HT-HP), clean fuel
    burner (green H2 / biomethane), behind-the-meter PV, grid import limit,
    peak electrical demand charge, and industrial thermal energy storage (TES).

    Guarantees ``hybrid["total_cost_eur"] <= baseline["total_cost_eur"]``
    whenever the natural gas boiler covers thermal demand, with exact per-step
    thermal, electrical, TES, and fuel/emissions conservation using ``math.fsum``.

    Args:
        params: Input configuration dict with time-series profiles, asset
            capacities/efficiencies, optional TES config, and EU ETS/CBAM
            compliance parameters.

    Returns:
        Structured dict with ``metadata``, ``baseline``, ``hybrid``,
        ``comparison``, ``carbon_switching_prices``, ``conservation``, and
        (when ``include_timeseries=True``) ``timeseries``.
    """
    inputs = _parse_inputs(params)
    dt = inputs.dt_hours

    baseline = _run_baseline_gas_only(inputs)
    hybrid = _optimize_dispatch(inputs, baseline)

    heat_demand_kwh = math.fsum(d * dt for d in inputs.heat_demand_kw_th)
    base_gas_heat_kwh = math.fsum(q * dt for q in baseline.gas_heat_kw)
    base_gas_fuel_kwh = math.fsum(baseline.gas_fuel_kwh)

    hyb_gas_heat_kwh = math.fsum(q * dt for q in hybrid.gas_heat_kw)
    hyb_eb_heat_kwh = math.fsum(q * dt for q in hybrid.eb_heat_kw)
    hyb_hp_heat_kwh = math.fsum(q * dt for q in hybrid.hp_heat_kw)
    hyb_cf_heat_kwh = math.fsum(q * dt for q in hybrid.cf_heat_kw)
    hyb_total_gen_kwh = (
        hyb_gas_heat_kwh + hyb_eb_heat_kwh + hyb_hp_heat_kwh + hyb_cf_heat_kwh
    )

    hyb_gas_fuel_kwh = math.fsum(hybrid.gas_fuel_kwh)
    hyb_cf_fuel_kwh = math.fsum(hybrid.clean_fuel_kwh)
    hyb_total_elec_kwh = math.fsum(p * dt for p in hybrid.total_elec_kw)
    hyb_grid_import_kwh = math.fsum(p * dt for p in hybrid.grid_import_kw)
    pv_gen_kwh = math.fsum(p * dt for p in inputs.pv_generation_kw)
    pv_self_kwh = math.fsum(p * dt for p in hybrid.pv_self_consumed_kw)
    pv_surplus_kwh = math.fsum(p * dt for p in hybrid.pv_surplus_kw)

    tes = inputs.tes
    tes_charge_kwh = math.fsum(q * dt for q in hybrid.tes_charge_kw)
    tes_discharge_kwh = math.fsum(q * dt for q in hybrid.tes_discharge_kw)
    tes_standby_loss_kwh = math.fsum(hybrid.tes_standby_loss_kwh)
    tes_charge_loss_kwh = math.fsum(
        (1.0 - tes.eta_charge) * q * dt for q in hybrid.tes_charge_kw
    )
    tes_discharge_loss_kwh = math.fsum(
        (1.0 / tes.eta_discharge - 1.0) * q * dt for q in hybrid.tes_discharge_kw
    )

    total_cost_savings_eur = baseline.total_cost_eur - hybrid.total_cost_eur
    total_cost_savings_pct: float | None = (
        (total_cost_savings_eur / baseline.total_cost_eur) * 100.0
        if baseline.total_cost_eur > 1e-12
        else None
    )
    energy_om_delta_eur = hybrid.energy_om_cost_eur - baseline.energy_om_cost_eur
    carbon_cost_savings_eur = baseline.net_carbon_cost_eur - hybrid.net_carbon_cost_eur

    avoided_s1 = baseline.scope1_tco2 - hybrid.scope1_tco2
    avoided_s2 = baseline.scope2_tco2 - hybrid.scope2_tco2
    avoided_s12 = baseline.total_emissions_tco2 - hybrid.total_emissions_tco2
    avoided_covered = baseline.covered_emissions_tco2 - hybrid.covered_emissions_tco2
    avoided_chargeable = (
        baseline.chargeable_emissions_tco2 - hybrid.chargeable_emissions_tco2
    )

    mac_ex_carbon: float | None = (
        energy_om_delta_eur / avoided_covered if avoided_covered > 1e-12 else None
    )
    mac_net_carbon: float | None = (
        (hybrid.total_cost_eur - baseline.total_cost_eur) / avoided_covered
        if avoided_covered > 1e-12
        else None
    )
    mac_s12_ex_carbon: float | None = (
        energy_om_delta_eur / avoided_s12 if avoided_s12 > 1e-12 else None
    )
    mac_s12_net_carbon: float | None = (
        (hybrid.total_cost_eur - baseline.total_cost_eur) / avoided_s12
        if avoided_s12 > 1e-12
        else None
    )

    cost_tol = _tol(max(1.0, abs(baseline.total_cost_eur), abs(hybrid.total_cost_eur)))
    unmet_tol = _tol(max(1.0, baseline.unmet_heat_kwh, hybrid.unmet_heat_kwh))
    dominance_satisfied = (
        hybrid.unmet_heat_kwh <= baseline.unmet_heat_kwh + unmet_tol
        and hybrid.total_cost_eur <= baseline.total_cost_eur + cost_tol
        if baseline.unmet_heat_kwh <= 1e-9
        else hybrid.unmet_heat_kwh <= baseline.unmet_heat_kwh + unmet_tol
    )

    macc_curve = _build_macc_curve(inputs, hybrid)
    csp_summary, csp_eb_ts, csp_hp_ts, csp_cf_ts = _compute_csp_series_and_summary(
        inputs
    )
    conservation = _verify_conservation(inputs, hybrid)

    result: dict[str, Any] = {
        "metadata": {
            "n_steps": inputs.n_steps,
            "dt_hours": dt,
            "horizon_hours": inputs.n_steps * dt,
            "year": inputs.ets_cbam.year,
            "cbam_phase_in_factor": inputs.ets_cbam.cbam_phase_in_factor,
            "free_allocation_factor": 1.0 - inputs.ets_cbam.cbam_phase_in_factor,
            "include_scope2_in_carbon_price": (
                inputs.ets_cbam.include_scope2_in_carbon_price
            ),
            "tradeable_free_allocation": inputs.ets_cbam.tradeable_free_allocation,
            "selected_strategy": hybrid.strategy,
            "effective_carbon_shadow_multiplier": hybrid.shadow_multiplier,
            "peak_grid_cap_kw": hybrid.peak_grid_cap_kw,
        },
        "baseline": {
            "total_cost_eur": baseline.total_cost_eur,
            "energy_om_cost_eur": baseline.energy_om_cost_eur,
            "fuel_cost_eur": baseline.fuel_cost_eur,
            "elec_cost_eur": baseline.elec_cost_eur,
            "pv_export_revenue_eur": baseline.pv_export_revenue_eur,
            "om_cost_eur": baseline.om_cost_eur,
            "demand_charge_eur": baseline.demand_charge_eur,
            "gross_carbon_cost_eur": baseline.gross_carbon_cost_eur,
            "free_allocation_credit_eur": baseline.free_allocation_credit_eur,
            "net_carbon_cost_eur": baseline.net_carbon_cost_eur,
            "heat_demand_kwh_th": heat_demand_kwh,
            "gas_heat_kwh_th": base_gas_heat_kwh,
            "gas_fuel_kwh": base_gas_fuel_kwh,
            "unmet_heat_kwh_th": baseline.unmet_heat_kwh,
            "ets_cbam": _ets_dict_from_dispatch(inputs, baseline),
        },
        "hybrid": {
            "total_cost_eur": hybrid.total_cost_eur,
            "energy_om_cost_eur": hybrid.energy_om_cost_eur,
            "fuel_cost_eur": hybrid.fuel_cost_eur,
            "grid_import_cost_eur": hybrid.grid_import_cost_eur,
            "pv_export_revenue_eur": hybrid.pv_export_revenue_eur,
            "elec_cost_eur": hybrid.elec_cost_eur,
            "om_cost_eur": hybrid.om_cost_eur,
            "demand_charge_eur": hybrid.demand_charge_eur,
            "gross_carbon_cost_eur": hybrid.gross_carbon_cost_eur,
            "free_allocation_credit_eur": hybrid.free_allocation_credit_eur,
            "net_carbon_cost_eur": hybrid.net_carbon_cost_eur,
            "heat_demand_kwh_th": heat_demand_kwh,
            "gas_heat_kwh_th": hyb_gas_heat_kwh,
            "electric_boiler_heat_kwh_th": hyb_eb_heat_kwh,
            "hthp_heat_kwh_th": hyb_hp_heat_kwh,
            "clean_fuel_heat_kwh_th": hyb_cf_heat_kwh,
            "unmet_heat_kwh_th": hybrid.unmet_heat_kwh,
            "gas_fuel_kwh": hyb_gas_fuel_kwh,
            "clean_fuel_kwh": hyb_cf_fuel_kwh,
            "total_elec_consumption_kwh": hyb_total_elec_kwh,
            "grid_import_kwh": hyb_grid_import_kwh,
            "pv_generation_kwh": pv_gen_kwh,
            "pv_self_consumed_kwh": pv_self_kwh,
            "pv_surplus_kwh": pv_surplus_kwh,
            "peak_grid_import_kw": hybrid.peak_grid_import_kw,
            "electrification_share": (
                (hyb_eb_heat_kwh + hyb_hp_heat_kwh) / hyb_total_gen_kwh
                if hyb_total_gen_kwh > 1e-12
                else 0.0
            ),
            "clean_fuel_share": (
                hyb_cf_heat_kwh / hyb_total_gen_kwh
                if hyb_total_gen_kwh > 1e-12
                else 0.0
            ),
            "gas_share": (
                hyb_gas_heat_kwh / hyb_total_gen_kwh
                if hyb_total_gen_kwh > 1e-12
                else 0.0
            ),
            "tes_charge_kwh_th": tes_charge_kwh,
            "tes_discharge_kwh_th": tes_discharge_kwh,
            "tes_standby_loss_kwh_th": tes_standby_loss_kwh,
            "tes_charge_loss_kwh_th": tes_charge_loss_kwh,
            "tes_discharge_loss_kwh_th": tes_discharge_loss_kwh,
            "tes_energy_init_kwh_th": hybrid.tes_energy_kwh[0],
            "tes_energy_final_kwh_th": hybrid.tes_energy_kwh[-1],
            "ets_cbam": _ets_dict_from_dispatch(inputs, hybrid),
        },
        "comparison": {
            "total_cost_savings_eur": total_cost_savings_eur,
            "total_cost_savings_pct": total_cost_savings_pct,
            "energy_om_cost_delta_eur": energy_om_delta_eur,
            "carbon_cost_savings_eur": carbon_cost_savings_eur,
            "avoided_scope1_tco2": avoided_s1,
            "avoided_scope2_tco2": avoided_s2,
            "avoided_scope12_tco2": avoided_s12,
            "avoided_covered_tco2": avoided_covered,
            "avoided_chargeable_tco2": avoided_chargeable,
            "mac_ex_carbon_eur_per_tco2": mac_ex_carbon,
            "mac_net_of_carbon_eur_per_tco2": mac_net_carbon,
            "mac_scope12_ex_carbon_eur_per_tco2": mac_s12_ex_carbon,
            "mac_scope12_net_of_carbon_eur_per_tco2": mac_s12_net_carbon,
            "dominance_satisfied": dominance_satisfied,
            "macc_curve": macc_curve,
        },
        "carbon_switching_prices": csp_summary,
        "conservation": conservation,
    }

    if inputs.include_timeseries:
        result["timeseries"] = {
            "gas_heat_kw_th": hybrid.gas_heat_kw,
            "electric_boiler_heat_kw_th": hybrid.eb_heat_kw,
            "hthp_heat_kw_th": hybrid.hp_heat_kw,
            "clean_fuel_heat_kw_th": hybrid.cf_heat_kw,
            "unmet_heat_kw_th": hybrid.unmet_heat_kw,
            "tes_charge_kw_th": hybrid.tes_charge_kw,
            "tes_discharge_kw_th": hybrid.tes_discharge_kw,
            "tes_energy_kwh_th": hybrid.tes_energy_kwh,
            "tes_soc": hybrid.tes_soc,
            "tes_standby_loss_kwh_th": hybrid.tes_standby_loss_kwh,
            "electric_boiler_elec_kw": hybrid.eb_elec_kw,
            "hthp_elec_kw": hybrid.hp_elec_kw,
            "total_elec_kw": hybrid.total_elec_kw,
            "grid_import_kw": hybrid.grid_import_kw,
            "pv_self_consumed_kw": hybrid.pv_self_consumed_kw,
            "pv_surplus_kw": hybrid.pv_surplus_kw,
            "gas_fuel_kwh": hybrid.gas_fuel_kwh,
            "clean_fuel_kwh": hybrid.clean_fuel_kwh,
            "scope1_emissions_kg": hybrid.scope1_kg,
            "scope2_emissions_kg": hybrid.scope2_kg,
            "csp_electric_boiler_eur_per_tco2": csp_eb_ts,
            "csp_hthp_eur_per_tco2": csp_hp_ts,
            "csp_clean_fuel_eur_per_tco2": csp_cf_ts,
        }

    return result
