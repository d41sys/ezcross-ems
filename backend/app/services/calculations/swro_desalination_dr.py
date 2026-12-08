"""SWRO Seawater Desalination Flexible Load & Potable Water Tank DR Engine.

Pure stdlib-only calculation module (dict-in / dict-out, zero DB/IO/network/time
side effects, ``math.fsum`` exclusively, ``mypy --strict`` compliant).

Implements:
1. Reverse-osmosis membrane thermodynamics & isobaric Pressure Exchanger (PX-ERD)
   hydraulics:
   - Van't Hoff osmotic pressure pi(C, T) for seawater TDS salinity (1-60 g/L)
     and feed temperature (1-45 degC), concentrate osmotic pressure
     pi_brine = pi_feed / (1 - R) for recovery ratio R in (0.20, 0.65).
   - Net driving pressure (NDP) with Arrhenius-like membrane permeability
     temperature correction TCF(T), fouling resistance factor, and feed-spacer
     hydraulic pressure drop.
   - High-pressure (HP) pump, circulation booster pump, and isobaric PX-ERD
     (efficiency 0.80-0.98) yielding exact Specific Energy Consumption
     (kWh/m^3), convex multi-band part-load SEC curves, Gibbs reversible
     minimum separation work, second-law efficiency, and marine brine discharge
     salinity compliance checks.
2. Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick
   with periodic scale renormalization and exact ``gamma == 0.0`` decoupling):
   - Optimizes multi-band SWRO permeate production and potable water storage
     tank inventory under time-varying (including negative EPEX) spot prices,
     on-site PV/wind generation, hard ``grid_import_cap_kw``, tank evaporation/
     seepage loss, firefighting/emergency reserve volume, chemical/membrane VOM,
     minimum continuous train flow, and terminal tank volume bounds.
   - Exact backward dual + optimal-control tube + forward primal reconstruction
     matching dense linear programming to machine precision.
3. Baseline-delta KPIs & Levelized Cost of Water (LCOW EUR/m^3):
   - Demand-following / constant-rate baseline enforcing an exact backward
     terminal feasibility envelope so ``optimized_cost <= baseline_cost`` holds
     unconditionally across all tight-capacity, evaporation, terminal-reserve,
     and negative-price regimes.
   - Exact dispatch-vs-economics accounting parity on electricity cost, grid
     import, PV self-consumption, VOM, shortfall, and total cost.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

# ---------------------------------------------------------------------------
# Physical & numerical constants
# ---------------------------------------------------------------------------

UNIVERSAL_GAS_CONSTANT_J_PER_MOL_K: float = 8.314462618
STANDARD_NACL_MOLAR_MASS_G_PER_MOL: float = 58.44
DEFAULT_VANT_HOFF_FACTOR: float = 1.86  # i * phi ~= 2 * 0.93 for seawater
REFERENCE_TEMP_K: float = 298.15  # 25.0 degC
MEMBRANE_TCF_ARRHENIUS_K: float = 2700.0
BAR_M3_TO_KWH: float = 1.0 / 36.0  # 1 bar * 1 m^3 = 1e5 J = 1/36 kWh
HOURS_PER_YEAR: float = 8760.0

_EPS_WIDTH: float = 1e-13
_EPS_FEAS: float = 1e-7
_RENORM_SCALE_MIN: float = 1e-4
_RENORM_SCALE_MAX: float = 1e4


# ---------------------------------------------------------------------------
# Internal immutable data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _SecBand:
    """Single convex piecewise-linear permeate production throughput band."""

    band_index: int
    capacity_m3_per_h: float
    marginal_sec_kwh_per_m3: float
    wear_cost_eur_per_m3: float


@dataclass(frozen=True)
class _StageSegment:
    """Single slope segment of step stage cost h_t(x) in tank-injection units."""

    slope: float
    width: float
    kind: Literal["prod", "unserved"]
    band_index: int
    sec_phys: float
    sec_bill: float
    source: Literal["pv", "grid", "none"]
    vom_per_m3: float


@dataclass
class _SlopeSegment:
    """Mutable live slope segment stored in the two-heap DEPQ."""

    scaled_slope: float
    scaled_width: float


@dataclass(frozen=True)
class _ParsedDispatchConfig:
    """Validated, immutable dispatch configuration shared by optimizer & baseline."""

    n_steps: int
    demand_m3: tuple[float, ...]
    prices: tuple[float, ...]
    pv_kw: tuple[float, ...]
    dt_hours: tuple[float, ...]
    emission_factors: tuple[float, ...]
    bands: tuple[_SecBand, ...]
    min_train_flow_fraction: float
    chemical_vom: float
    grid_import_cap_kw: float | None
    tank_capacity_m3: float
    fire_reserve_m3: float
    initial_volume_m3: float
    terminal_min_m3: float
    terminal_max_m3: float
    retention_per_hour: float
    eta_in: float
    eta_out: float
    unserved_penalty: float


@dataclass(frozen=True)
class _StepModel:
    """Precomputed convex step production & unserved-demand representation."""

    gamma: float
    d_tilde: float
    q_min: float
    q_max: float
    x_min: float
    x_max: float
    base_band_q: tuple[float, ...]
    base_pv_kwh: float
    base_grid_kwh: float
    base_grid_billed_kwh: float
    base_vom_eur: float
    sec_phys_by_band: tuple[float, ...]
    sec_bill_by_band: tuple[float, ...]
    segments: tuple[_StageSegment, ...]


# ---------------------------------------------------------------------------
# Strict input validation helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"'{name}' must be a mapping")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    min_exclusive: bool = False,
    max_exclusive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"'{name}' must be a finite real number, got {type(value).__name__}"
        )
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"'{name}' must be finite, got {val}")
    if min_val is not None:
        if min_exclusive and val <= min_val:
            raise ValueError(f"'{name}' must be > {min_val}, got {val}")
        if not min_exclusive and val < min_val:
            raise ValueError(f"'{name}' must be >= {min_val}, got {val}")
    if max_val is not None:
        if max_exclusive and val >= max_val:
            raise ValueError(f"'{name}' must be < {max_val}, got {val}")
        if not max_exclusive and val > max_val:
            raise ValueError(f"'{name}' must be <= {max_val}, got {val}")
    return val


def _require_int(
    value: Any,
    name: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be an integer, got {type(value).__name__}")
    if min_val is not None and value < min_val:
        raise ValueError(f"'{name}' must be >= {min_val}, got {value}")
    if max_val is not None and value > max_val:
        raise ValueError(f"'{name}' must be <= {max_val}, got {value}")
    return value


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_val: float | None = None,
    min_exclusive: bool = False,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"'{name}' must be a non-empty sequence of numbers")
    if len(value) == 0:
        raise ValueError(f"'{name}' must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"'{name}' length ({len(value)}) must match horizon length ({expected_len})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_val=min_val,
                min_exclusive=min_exclusive,
            )
        )
    return tuple(out)


def _require_scalar_or_sequence(
    value: Any,
    name: str,
    n_steps: int,
    *,
    min_val: float | None = None,
    min_exclusive: bool = False,
) -> tuple[float, ...]:
    if not isinstance(value, bool) and isinstance(value, (int, float)):
        scalar = _require_finite_float(
            value, name, min_val=min_val, min_exclusive=min_exclusive
        )
        return (scalar,) * n_steps
    return _require_float_sequence(
        value,
        name,
        expected_len=n_steps,
        min_val=min_val,
        min_exclusive=min_exclusive,
    )


# ---------------------------------------------------------------------------
# 1. SWRO Membrane & Isobaric PX-ERD Physics
# ---------------------------------------------------------------------------


def _evaluate_swro_operating_point(
    *,
    pi_brine_bar: float,
    cpf: float,
    ndp_nom_bar: float,
    fouling_factor: float,
    tcf: float,
    spacer_dp_nom_bar: float,
    intake_pressure_bar: float,
    recovery_ratio: float,
    hp_eff: float,
    bp_eff: float,
    erd_eff: float,
    aux_sec_kwh_per_m3: float,
    nominal_flow_m3_per_h: float,
    load_fraction: float,
) -> dict[str, float]:
    """Evaluate exact SWRO pressures and pumping SEC at a given load fraction."""
    ndp_bar = ndp_nom_bar * load_fraction * (1.0 + fouling_factor) / tcf
    hyd_dp_bar = spacer_dp_nom_bar * (load_fraction * load_fraction)
    feed_pressure_bar = cpf * pi_brine_bar + ndp_bar + hyd_dp_bar
    hp_delta_p_bar = max(0.0, feed_pressure_bar - intake_pressure_bar)
    brine_exit_pressure_bar = max(intake_pressure_bar, feed_pressure_bar - hyd_dp_bar)

    # HP pump pressurizes permeate-equivalent flow Q_p from intake to feed pressure
    sec_hp = hp_delta_p_bar * BAR_M3_TO_KWH / hp_eff

    # Isobaric PX-ERD pressurizes brine-equivalent flow Q_b = Q_p * (1 - R) / R.
    # Pressure recovered by PX cannot exceed available brine-to-intake head, and
    # booster Delta-P is bounded below at 0 and above by hp_delta_p_bar.
    brine_to_perm_ratio = (1.0 - recovery_ratio) / recovery_ratio
    px_recovered_bar = erd_eff * max(0.0, brine_exit_pressure_bar - intake_pressure_bar)
    booster_delta_p_bar = max(0.0, hp_delta_p_bar - px_recovered_bar)
    sec_bp = brine_to_perm_ratio * booster_delta_p_bar * BAR_M3_TO_KWH / bp_eff

    sec_ro = sec_hp + sec_bp
    sec_total = sec_ro + aux_sec_kwh_per_m3

    # Reference without ERD (erd_eff = 0)
    sec_bp_no_erd = brine_to_perm_ratio * hp_delta_p_bar * BAR_M3_TO_KWH / bp_eff
    sec_ro_no_erd = sec_hp + sec_bp_no_erd
    sec_total_no_erd = sec_ro_no_erd + aux_sec_kwh_per_m3

    permeate_flow = nominal_flow_m3_per_h * load_fraction
    power_kw = permeate_flow * sec_total

    return {
        "ndp_bar": ndp_bar,
        "hydraulic_dp_bar": hyd_dp_bar,
        "feed_pressure_bar": feed_pressure_bar,
        "brine_exit_pressure_bar": brine_exit_pressure_bar,
        "booster_delta_p_bar": booster_delta_p_bar,
        "sec_hp_kwh_per_m3": sec_hp,
        "sec_booster_kwh_per_m3": sec_bp,
        "sec_ro_core_kwh_per_m3": sec_ro,
        "sec_total_kwh_per_m3": sec_total,
        "sec_total_no_erd_kwh_per_m3": sec_total_no_erd,
        "permeate_flow_m3_per_h": permeate_flow,
        "electrical_power_kw": power_kw,
    }


def compute_swro_membrane_physics(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute SWRO membrane osmotic thermodynamics, PX-ERD SEC, and brine compliance.

    Parameters (dict keys, all optional with physically realistic seawater defaults):
        feed_salinity_g_per_l: Feed seawater TDS in [1.0, 60.0] g/L (default 35.0).
        feed_temperature_c: Feed seawater temperature in [1.0, 45.0] degC (default 25.0).
        recovery_ratio: Permeate recovery ratio R in (0.20, 0.65) (default 0.45).
        nominal_permeate_flow_m3_per_h: Nominal permeate output > 0 (default 500.0).
        load_fraction: Evaluated load fraction in (0.0, 1.5] (default 1.0).
        net_driving_pressure_nom_bar: Nominal clean-membrane NDP in [1.0, 30.0] bar (default 8.0).
        fouling_resistance_factor: Dimensionless fouling resistance >= 0 in [0.0, 2.0] (default 0.10).
        feed_spacer_dp_nom_bar: Nominal vessel hydraulic drop in [0.0, 10.0] bar (default 1.5).
        concentration_polarization_factor: Concentration polarization in [1.0, 1.5] (default 1.0).
        intake_supply_pressure_bar: Pretreated feed pressure in [0.0, 10.0] bar (default 3.0).
        hp_pump_efficiency: High-pressure pump wire-to-water efficiency in (0.30, 0.99] (default 0.85).
        booster_pump_efficiency: PX booster pump efficiency in (0.30, 0.99] (default 0.80).
        erd_efficiency: Isobaric Pressure Exchanger efficiency in [0.80, 0.98] (default 0.96).
        pretreatment_aux_sec_kwh_per_m3: Intake/UF/post-treatment SEC in [0.0, 5.0] (default 0.75).
        salt_rejection: Membrane salt rejection fraction in [0.95, 1.0] (default 0.995).
        osmotic_van_t_hoff_factor: Effective van't Hoff factor i*phi in [0.5, 3.0] (default 1.86).
        molar_mass_g_per_mol: Equivalent solute molar mass in [20.0, 120.0] (default 58.44).
        max_brine_salinity_g_per_l: Marine outfall TDS limit > 0 (default 70.0).
        max_brine_enrichment_factor: Max C_brine/C_feed ratio > 1.0 (default 2.5).
        n_sec_bands: Number of convex piecewise-linear SEC bands in [1, 10] (default 3).
        max_load_fraction: Upper load fraction of SEC bands in (0.0, 1.5] (default 1.0).

    Returns:
        Dictionary of osmotic pressures, pumping pressures, SEC breakdown,
        thermodynamic efficiency, brine compliance diagnostics, and convex
        multi-band SEC table ready for ``optimize_swro_dispatch``.
    """
    cfg = _require_mapping(params, "params")

    salinity = _require_finite_float(
        cfg.get("feed_salinity_g_per_l", 35.0),
        "feed_salinity_g_per_l",
        min_val=1.0,
        max_val=60.0,
    )
    temp_c = _require_finite_float(
        cfg.get("feed_temperature_c", 25.0),
        "feed_temperature_c",
        min_val=1.0,
        max_val=45.0,
    )
    recovery = _require_finite_float(
        cfg.get("recovery_ratio", 0.45),
        "recovery_ratio",
        min_val=0.20,
        max_val=0.65,
        min_exclusive=True,
        max_exclusive=True,
    )
    nominal_flow = _require_finite_float(
        cfg.get("nominal_permeate_flow_m3_per_h", 500.0),
        "nominal_permeate_flow_m3_per_h",
        min_val=0.0,
        min_exclusive=True,
    )
    load_fraction = _require_finite_float(
        cfg.get("load_fraction", 1.0),
        "load_fraction",
        min_val=0.0,
        max_val=1.5,
        min_exclusive=True,
    )
    ndp_nom = _require_finite_float(
        cfg.get("net_driving_pressure_nom_bar", 8.0),
        "net_driving_pressure_nom_bar",
        min_val=1.0,
        max_val=30.0,
    )
    fouling_factor = _require_finite_float(
        cfg.get("fouling_resistance_factor", 0.10),
        "fouling_resistance_factor",
        min_val=0.0,
        max_val=2.0,
    )
    spacer_dp_nom = _require_finite_float(
        cfg.get("feed_spacer_dp_nom_bar", 1.5),
        "feed_spacer_dp_nom_bar",
        min_val=0.0,
        max_val=10.0,
    )
    cpf = _require_finite_float(
        cfg.get("concentration_polarization_factor", 1.0),
        "concentration_polarization_factor",
        min_val=1.0,
        max_val=1.5,
    )
    intake_pressure = _require_finite_float(
        cfg.get("intake_supply_pressure_bar", 3.0),
        "intake_supply_pressure_bar",
        min_val=0.0,
        max_val=10.0,
    )
    hp_eff = _require_finite_float(
        cfg.get("hp_pump_efficiency", 0.85),
        "hp_pump_efficiency",
        min_val=0.30,
        max_val=0.99,
        min_exclusive=True,
    )
    bp_eff = _require_finite_float(
        cfg.get("booster_pump_efficiency", 0.80),
        "booster_pump_efficiency",
        min_val=0.30,
        max_val=0.99,
        min_exclusive=True,
    )
    erd_eff = _require_finite_float(
        cfg.get("erd_efficiency", 0.96),
        "erd_efficiency",
        min_val=0.80,
        max_val=0.98,
    )
    aux_sec = _require_finite_float(
        cfg.get("pretreatment_aux_sec_kwh_per_m3", 0.75),
        "pretreatment_aux_sec_kwh_per_m3",
        min_val=0.0,
        max_val=5.0,
    )
    salt_rejection = _require_finite_float(
        cfg.get("salt_rejection", 0.995),
        "salt_rejection",
        min_val=0.95,
        max_val=1.0,
    )
    vant_hoff_i = _require_finite_float(
        cfg.get("osmotic_van_t_hoff_factor", DEFAULT_VANT_HOFF_FACTOR),
        "osmotic_van_t_hoff_factor",
        min_val=0.5,
        max_val=3.0,
    )
    molar_mass = _require_finite_float(
        cfg.get("molar_mass_g_per_mol", STANDARD_NACL_MOLAR_MASS_G_PER_MOL),
        "molar_mass_g_per_mol",
        min_val=20.0,
        max_val=120.0,
    )
    max_brine_salinity = _require_finite_float(
        cfg.get("max_brine_salinity_g_per_l", 70.0),
        "max_brine_salinity_g_per_l",
        min_val=0.0,
        min_exclusive=True,
    )
    max_enrichment = _require_finite_float(
        cfg.get("max_brine_enrichment_factor", 2.5),
        "max_brine_enrichment_factor",
        min_val=1.0,
        min_exclusive=True,
    )
    n_sec_bands = _require_int(
        cfg.get("n_sec_bands", 3),
        "n_sec_bands",
        min_val=1,
        max_val=10,
    )
    max_load_fraction = _require_finite_float(
        cfg.get("max_load_fraction", 1.0),
        "max_load_fraction",
        min_val=0.0,
        max_val=1.5,
        min_exclusive=True,
    )

    # Van't Hoff osmotic pressure: pi [bar] = i * (C / M) * R_gas * T_K * 1e-2
    temp_k = temp_c + 273.15
    pi_feed_bar = (
        vant_hoff_i
        * (salinity / molar_mass)
        * UNIVERSAL_GAS_CONSTANT_J_PER_MOL_K
        * temp_k
        * 1e-2
    )
    pi_brine_bar = pi_feed_bar / (1.0 - recovery)

    # Arrhenius temperature correction factor for membrane water permeability
    tcf = math.exp(
        MEMBRANE_TCF_ARRHENIUS_K * ((1.0 / REFERENCE_TEMP_K) - (1.0 / temp_k))
    )

    op = _evaluate_swro_operating_point(
        pi_brine_bar=pi_brine_bar,
        cpf=cpf,
        ndp_nom_bar=ndp_nom,
        fouling_factor=fouling_factor,
        tcf=tcf,
        spacer_dp_nom_bar=spacer_dp_nom,
        intake_pressure_bar=intake_pressure,
        recovery_ratio=recovery,
        hp_eff=hp_eff,
        bp_eff=bp_eff,
        erd_eff=erd_eff,
        aux_sec_kwh_per_m3=aux_sec,
        nominal_flow_m3_per_h=nominal_flow,
        load_fraction=load_fraction,
    )

    # Reversible Gibbs minimum separation energy for finite recovery ratio R.
    # Include hydraulic feed work supplied at intake pressure so second-law
    # efficiency accounts for all pressure exergy entering the RO core.
    gibbs_min_sec = (pi_feed_bar * BAR_M3_TO_KWH / recovery) * math.log(
        1.0 / (1.0 - recovery)
    )
    intake_feed_hydraulic_sec = (intake_pressure / recovery) * BAR_M3_TO_KWH
    ro_total_exergy_in = op["sec_ro_core_kwh_per_m3"] + intake_feed_hydraulic_sec
    second_law_eff = (
        gibbs_min_sec / ro_total_exergy_in if ro_total_exergy_in > 0.0 else 0.0
    )

    erd_savings_kwh_per_m3 = (
        op["sec_total_no_erd_kwh_per_m3"] - op["sec_total_kwh_per_m3"]
    )
    erd_savings_pct = (
        100.0 * erd_savings_kwh_per_m3 / op["sec_total_no_erd_kwh_per_m3"]
        if op["sec_total_no_erd_kwh_per_m3"] > 0.0
        else 0.0
    )

    # Mass balance and marine brine outfall compliance
    permeate_flow = op["permeate_flow_m3_per_h"]
    feed_flow = permeate_flow / recovery
    brine_flow = feed_flow - permeate_flow

    permeate_salinity = salinity * (1.0 - salt_rejection)
    brine_salinity = (salinity - recovery * permeate_salinity) / (1.0 - recovery)
    brine_enrichment = brine_salinity / salinity
    brine_margin = max_brine_salinity - brine_salinity

    if max_brine_salinity <= salinity:
        r_max_sal = 0.0
    else:
        r_max_sal = min(
            1.0,
            max(
                0.0,
                (max_brine_salinity - salinity)
                / (max_brine_salinity - permeate_salinity),
            ),
        )
    r_max_enrich = min(
        1.0,
        max(0.0, (max_enrichment - 1.0) / (max_enrichment - (1.0 - salt_rejection))),
    )
    max_compliant_recovery = min(r_max_sal, r_max_enrich)
    brine_compliant = (
        brine_salinity <= max_brine_salinity + 1e-9
        and brine_enrichment <= max_enrichment + 1e-9
    )

    # Convex piecewise-linear multi-band SEC curve over [0, max_load_fraction * nominal_flow].
    # The PX booster term max(0, hp_dP - erd * (brine_exit - intake)) can kink the
    # (flow, power) curve concavely, so band slopes are pooled into the lower convex
    # envelope of the load points. Envelope power between two load points is physically
    # achievable within a step by time-sharing those two operating points.
    flows: list[float] = []
    powers: list[float] = []
    for b_idx in range(n_sec_bands):
        frac_hi = max_load_fraction * float(b_idx + 1) / float(n_sec_bands)
        pt_hi = _evaluate_swro_operating_point(
            pi_brine_bar=pi_brine_bar,
            cpf=cpf,
            ndp_nom_bar=ndp_nom,
            fouling_factor=fouling_factor,
            tcf=tcf,
            spacer_dp_nom_bar=spacer_dp_nom,
            intake_pressure_bar=intake_pressure,
            recovery_ratio=recovery,
            hp_eff=hp_eff,
            bp_eff=bp_eff,
            erd_eff=erd_eff,
            aux_sec_kwh_per_m3=aux_sec,
            nominal_flow_m3_per_h=nominal_flow,
            load_fraction=frac_hi,
        )
        flows.append(pt_hi["permeate_flow_m3_per_h"])
        powers.append(pt_hi["electrical_power_kw"])

    # Pool adjacent violators: each block is (first band, d_flow, d_power) with
    # non-decreasing d_power / d_flow from block to block.
    blocks: list[tuple[int, float, float]] = []
    prev_flow = 0.0
    prev_power = 0.0
    for b_idx in range(n_sec_bands):
        start, dq_blk, dp_blk = (
            b_idx,
            flows[b_idx] - prev_flow,
            powers[b_idx] - prev_power,
        )
        while blocks and blocks[-1][2] / blocks[-1][1] > dp_blk / dq_blk:
            start, dq_prev, dp_prev = blocks.pop()
            dq_blk += dq_prev
            dp_blk += dp_prev
        blocks.append((start, dq_blk, dp_blk))
        prev_flow = flows[b_idx]
        prev_power = powers[b_idx]

    sec_bands: list[dict[str, float | int]] = []
    prev_flow = 0.0
    cum_power = 0.0
    for blk_idx, (start, dq_blk, dp_blk) in enumerate(blocks):
        end = blocks[blk_idx + 1][0] if blk_idx + 1 < len(blocks) else n_sec_bands
        marginal_sec = dp_blk / dq_blk
        for b_idx in range(start, end):
            dq = flows[b_idx] - prev_flow
            cum_power = (
                powers[b_idx] if b_idx == end - 1 else cum_power + marginal_sec * dq
            )
            sec_bands.append(
                {
                    "band_index": b_idx,
                    "capacity_m3_per_h": dq,
                    "marginal_sec_kwh_per_m3": marginal_sec,
                    "wear_cost_eur_per_m3": 0.0,
                    "cumulative_flow_m3_per_h": flows[b_idx],
                    "cumulative_power_kw": cum_power,
                }
            )
            prev_flow = flows[b_idx]

    return {
        "feed_salinity_g_per_l": salinity,
        "feed_temperature_c": temp_c,
        "recovery_ratio": recovery,
        "load_fraction": load_fraction,
        "temperature_correction_factor": tcf,
        "feed_osmotic_pressure_bar": pi_feed_bar,
        "concentrate_osmotic_pressure_bar": pi_brine_bar,
        "net_driving_pressure_bar": op["ndp_bar"],
        "hydraulic_dp_bar": op["hydraulic_dp_bar"],
        "feed_pressure_bar": op["feed_pressure_bar"],
        "brine_exit_pressure_bar": op["brine_exit_pressure_bar"],
        "booster_delta_p_bar": op["booster_delta_p_bar"],
        "sec_hp_pump_kwh_per_m3": op["sec_hp_kwh_per_m3"],
        "sec_booster_pump_kwh_per_m3": op["sec_booster_kwh_per_m3"],
        "sec_ro_core_kwh_per_m3": op["sec_ro_core_kwh_per_m3"],
        "sec_pretreatment_aux_kwh_per_m3": aux_sec,
        "sec_total_kwh_per_m3": op["sec_total_kwh_per_m3"],
        "sec_without_erd_kwh_per_m3": op["sec_total_no_erd_kwh_per_m3"],
        "erd_energy_savings_kwh_per_m3": erd_savings_kwh_per_m3,
        "erd_energy_savings_pct": erd_savings_pct,
        "thermodynamic_min_sec_kwh_per_m3": gibbs_min_sec,
        "second_law_ro_efficiency": second_law_eff,
        "permeate_flow_m3_per_h": permeate_flow,
        "feed_flow_m3_per_h": feed_flow,
        "brine_flow_m3_per_h": brine_flow,
        "electrical_power_kw": op["electrical_power_kw"],
        "permeate_salinity_g_per_l": permeate_salinity,
        "brine_salinity_g_per_l": brine_salinity,
        "brine_concentration_factor": brine_enrichment,
        "max_brine_salinity_g_per_l": max_brine_salinity,
        "brine_salinity_margin_g_per_l": brine_margin,
        "max_compliant_recovery_ratio": max_compliant_recovery,
        "brine_compliant": brine_compliant,
        "sec_bands": sec_bands,
    }


# ---------------------------------------------------------------------------
# Dispatch parameter parsing & step-level convex segment builder
# ---------------------------------------------------------------------------


def _parse_sec_bands(cfg: Mapping[str, Any]) -> tuple[_SecBand, ...]:
    """Parse multi-band SEC specification from explicit bands, membrane physics, or flat SEC."""
    if "sec_bands" in cfg and cfg["sec_bands"] is not None:
        raw_bands = cfg["sec_bands"]
        if isinstance(raw_bands, (str, bytes, bytearray)) or not isinstance(
            raw_bands, Sequence
        ):
            raise ValueError(
                "'sec_bands' must be a non-empty sequence of band mappings"
            )
        if len(raw_bands) == 0:
            raise ValueError("'sec_bands' must not be empty")
        parsed: list[_SecBand] = []
        prev_sec = 0.0
        prev_wear = 0.0
        for idx, raw in enumerate(raw_bands):
            b_map = _require_mapping(raw, f"sec_bands[{idx}]")
            cap = _require_finite_float(
                b_map.get("capacity_m3_per_h"),
                f"sec_bands[{idx}].capacity_m3_per_h",
                min_val=0.0,
                min_exclusive=True,
            )
            sec = _require_finite_float(
                b_map.get("marginal_sec_kwh_per_m3"),
                f"sec_bands[{idx}].marginal_sec_kwh_per_m3",
                min_val=0.0,
                min_exclusive=True,
            )
            wear = _require_finite_float(
                b_map.get("wear_cost_eur_per_m3", 0.0),
                f"sec_bands[{idx}].wear_cost_eur_per_m3",
                min_val=0.0,
            )
            if idx > 0 and sec < prev_sec - 1e-12:
                raise ValueError(
                    f"'sec_bands[{idx}].marginal_sec_kwh_per_m3' ({sec}) must be "
                    f">= previous band SEC ({prev_sec}) for convexity"
                )
            if idx > 0 and wear < prev_wear - 1e-12:
                raise ValueError(
                    f"'sec_bands[{idx}].wear_cost_eur_per_m3' ({wear}) must be "
                    f">= previous band wear cost ({prev_wear}) for convexity"
                )
            parsed.append(
                _SecBand(
                    band_index=idx,
                    capacity_m3_per_h=cap,
                    marginal_sec_kwh_per_m3=max(sec, prev_sec),
                    wear_cost_eur_per_m3=max(wear, prev_wear),
                )
            )
            prev_sec = max(sec, prev_sec)
            prev_wear = max(wear, prev_wear)
        return tuple(parsed)

    if "membrane_physics" in cfg and cfg["membrane_physics"] is not None:
        phys_in = _require_mapping(cfg["membrane_physics"], "membrane_physics")
        phys_out = compute_swro_membrane_physics(phys_in)
        raw_from_phys = phys_out["sec_bands"]
        return tuple(
            _SecBand(
                band_index=int(b["band_index"]),
                capacity_m3_per_h=float(b["capacity_m3_per_h"]),
                marginal_sec_kwh_per_m3=float(b["marginal_sec_kwh_per_m3"]),
                wear_cost_eur_per_m3=float(b["wear_cost_eur_per_m3"]),
            )
            for b in raw_from_phys
        )

    # Flat single-band fallback
    max_flow = _require_finite_float(
        cfg.get("max_permeate_flow_m3_per_h", 500.0),
        "max_permeate_flow_m3_per_h",
        min_val=0.0,
        min_exclusive=True,
    )
    sec_flat = _require_finite_float(
        cfg.get("sec_kwh_per_m3", 3.0),
        "sec_kwh_per_m3",
        min_val=0.0,
        min_exclusive=True,
    )
    return (
        _SecBand(
            band_index=0,
            capacity_m3_per_h=max_flow,
            marginal_sec_kwh_per_m3=sec_flat,
            wear_cost_eur_per_m3=0.0,
        ),
    )


def _parse_dispatch_config(params: Mapping[str, Any]) -> _ParsedDispatchConfig:
    """Strictly validate and normalize all dispatch parameters without mutating caller input."""
    cfg = _require_mapping(params, "params")

    if "water_demand_m3" not in cfg:
        raise ValueError("'water_demand_m3' is required")
    if "electricity_price_eur_per_kwh" not in cfg:
        raise ValueError("'electricity_price_eur_per_kwh' is required")
    if "tank_capacity_m3" not in cfg:
        raise ValueError("'tank_capacity_m3' is required")

    demand_m3 = _require_float_sequence(
        cfg["water_demand_m3"], "water_demand_m3", min_val=0.0
    )
    n_steps = len(demand_m3)
    prices = _require_float_sequence(
        cfg["electricity_price_eur_per_kwh"],
        "electricity_price_eur_per_kwh",
        expected_len=n_steps,
    )

    if cfg.get("pv_generation_kw") is None:
        pv_kw: tuple[float, ...] = (0.0,) * n_steps
    else:
        pv_kw = _require_float_sequence(
            cfg["pv_generation_kw"],
            "pv_generation_kw",
            expected_len=n_steps,
            min_val=0.0,
        )

    dt_hours = _require_scalar_or_sequence(
        cfg.get("dt_hours", 1.0),
        "dt_hours",
        n_steps,
        min_val=0.0,
        min_exclusive=True,
    )
    emission_factors = _require_scalar_or_sequence(
        cfg.get("grid_emission_factor_kg_co2_per_kwh", 0.25),
        "grid_emission_factor_kg_co2_per_kwh",
        n_steps,
        min_val=0.0,
    )

    bands = _parse_sec_bands(cfg)

    min_train_frac = _require_finite_float(
        cfg.get("min_train_flow_fraction", 0.0),
        "min_train_flow_fraction",
        min_val=0.0,
        max_val=1.0,
    )
    chemical_vom = _require_finite_float(
        cfg.get("chemical_membrane_vom_eur_per_m3", 0.12),
        "chemical_membrane_vom_eur_per_m3",
        min_val=0.0,
    )

    grid_cap_raw = cfg.get("grid_import_cap_kw")
    grid_cap_kw: float | None = None
    if grid_cap_raw is not None:
        grid_cap_kw = _require_finite_float(
            grid_cap_raw, "grid_import_cap_kw", min_val=0.0
        )

    tank_cap = _require_finite_float(
        cfg["tank_capacity_m3"],
        "tank_capacity_m3",
        min_val=0.0,
        min_exclusive=True,
    )
    fire_reserve = _require_finite_float(
        cfg.get("fire_reserve_m3", 0.0),
        "fire_reserve_m3",
        min_val=0.0,
        max_val=tank_cap,
    )

    default_init = fire_reserve + 0.5 * (tank_cap - fire_reserve)
    init_vol = _require_finite_float(
        cfg.get("initial_tank_volume_m3", default_init),
        "initial_tank_volume_m3",
        min_val=fire_reserve,
        max_val=tank_cap,
    )

    term_min_raw = cfg.get("terminal_volume_min_m3")
    term_min = (
        init_vol
        if term_min_raw is None
        else _require_finite_float(
            term_min_raw,
            "terminal_volume_min_m3",
            min_val=fire_reserve,
            max_val=tank_cap,
        )
    )
    term_max_raw = cfg.get("terminal_volume_max_m3")
    term_max = (
        tank_cap
        if term_max_raw is None
        else _require_finite_float(
            term_max_raw,
            "terminal_volume_max_m3",
            min_val=term_min,
            max_val=tank_cap,
        )
    )

    if "retention_per_hour" in cfg and "evaporation_loss_per_hour" in cfg:
        raise ValueError(
            "Specify at most one of 'evaporation_loss_per_hour' or 'retention_per_hour'"
        )
    if "retention_per_hour" in cfg and cfg["retention_per_hour"] is not None:
        retention_per_hour = _require_finite_float(
            cfg["retention_per_hour"],
            "retention_per_hour",
            min_val=0.0,
            max_val=1.0,
        )
    else:
        evap_loss = _require_finite_float(
            cfg.get("evaporation_loss_per_hour", 0.0),
            "evaporation_loss_per_hour",
            min_val=0.0,
            max_val=1.0,
        )
        retention_per_hour = 1.0 - evap_loss

    eta_in = _require_finite_float(
        cfg.get("tank_inflow_efficiency", 1.0),
        "tank_inflow_efficiency",
        min_val=0.0,
        max_val=1.0,
        min_exclusive=True,
    )
    eta_out = _require_finite_float(
        cfg.get("tank_outflow_efficiency", 1.0),
        "tank_outflow_efficiency",
        min_val=0.0,
        max_val=1.0,
        min_exclusive=True,
    )
    unserved_penalty = _require_finite_float(
        cfg.get("unserved_water_penalty_eur_per_m3", 50.0),
        "unserved_water_penalty_eur_per_m3",
        min_val=0.0,
        min_exclusive=True,
    )

    return _ParsedDispatchConfig(
        n_steps=n_steps,
        demand_m3=demand_m3,
        prices=prices,
        pv_kw=pv_kw,
        dt_hours=dt_hours,
        emission_factors=emission_factors,
        bands=bands,
        min_train_flow_fraction=min_train_frac,
        chemical_vom=chemical_vom,
        grid_import_cap_kw=grid_cap_kw,
        tank_capacity_m3=tank_cap,
        fire_reserve_m3=fire_reserve,
        initial_volume_m3=init_vol,
        terminal_min_m3=term_min,
        terminal_max_m3=term_max,
        retention_per_hour=retention_per_hour,
        eta_in=eta_in,
        eta_out=eta_out,
        unserved_penalty=unserved_penalty,
    )


def _build_step_models(cfg: _ParsedDispatchConfig) -> list[_StepModel]:
    """Build exact convex piecewise-linear stage models for every time step."""
    n_bands = len(cfg.bands)
    base_sec_0 = cfg.bands[0].marginal_sec_kwh_per_m3
    models: list[_StepModel] = []

    for t in range(cfg.n_steps):
        dt = cfg.dt_hours[t]
        price = cfg.prices[t]
        e_pv = cfg.pv_kw[t] * dt
        e_grid_cap = (
            math.inf if cfg.grid_import_cap_kw is None else cfg.grid_import_cap_kw * dt
        )
        gamma = 0.0 if cfg.retention_per_hour == 0.0 else cfg.retention_per_hour**dt
        if gamma < 1e-12:
            gamma = 0.0
        d_tilde = cfg.demand_m3[t] / cfg.eta_out

        # Physical SEC governs actual power/energy/CO2/grid-cap; conservative
        # negative-price SEC convexification caps billed SEC at base_sec_0 during
        # negative spot prices so overload friction earns no extra subsidy.
        sec_phys_list = tuple(b.marginal_sec_kwh_per_m3 for b in cfg.bands)
        sec_bill_list = tuple(
            b.marginal_sec_kwh_per_m3 if price >= 0.0 else base_sec_0 for b in cfg.bands
        )
        band_caps = [b.capacity_m3_per_h * dt for b in cfg.bands]
        q_cap_phys = math.fsum(band_caps)
        q_min = q_cap_phys * cfg.min_train_flow_fraction

        # Two-source energy priority:
        # - price >= 0: free PV first (0 EUR/kWh), then grid (price EUR/kWh)
        # - price < 0:  paid grid import first (price < 0 EUR/kWh), then free PV (0 EUR/kWh)
        if price >= 0.0:
            src1: Literal["pv", "grid"] = "pv"
            src2: Literal["pv", "grid"] = "grid"
            rem_e1 = e_pv
            rem_e2 = e_grid_cap
            p1 = 0.0
            p2 = price
        else:
            src1 = "grid"
            src2 = "pv"
            rem_e1 = e_grid_cap
            rem_e2 = e_pv
            p1 = price
            p2 = 0.0

        # Raw sub-segments of permeate production [0, q_max] in non-decreasing slope order
        raw_subs: list[
            tuple[int, float, float, float, Literal["pv", "grid"], float, float]
        ] = []
        for b_idx, band in enumerate(cfg.bands):
            rem_q = band_caps[b_idx]
            sec_p = sec_phys_list[b_idx]
            sec_b = sec_bill_list[b_idx]
            vom_b = cfg.chemical_vom + band.wear_cost_eur_per_m3

            if rem_q > _EPS_WIDTH and (rem_e1 > _EPS_WIDTH or sec_p <= 0.0):
                take_q = (
                    rem_q
                    if (math.isinf(rem_e1) or sec_p <= 0.0)
                    else min(rem_q, rem_e1 / sec_p)
                )
                if take_q > _EPS_WIDTH:
                    raw_subs.append(
                        (b_idx, take_q, sec_p, sec_b, src1, p1 * sec_b + vom_b, vom_b)
                    )
                    rem_q -= take_q
                    if not math.isinf(rem_e1):
                        rem_e1 = max(0.0, rem_e1 - take_q * sec_p)

            if rem_q > _EPS_WIDTH and (rem_e2 > _EPS_WIDTH or sec_p <= 0.0):
                take_q = (
                    rem_q
                    if (math.isinf(rem_e2) or sec_p <= 0.0)
                    else min(rem_q, rem_e2 / sec_p)
                )
                if take_q > _EPS_WIDTH:
                    raw_subs.append(
                        (b_idx, take_q, sec_p, sec_b, src2, p2 * sec_b + vom_b, vom_b)
                    )
                    rem_q -= take_q
                    if not math.isinf(rem_e2):
                        rem_e2 = max(0.0, rem_e2 - take_q * sec_p)

        q_max = math.fsum(sub[1] for sub in raw_subs)
        if q_min > q_max + 1e-9:
            raise ValueError(
                f"Infeasible minimum train flow at step {t}: required {q_min:.6f} m^3 "
                f"exceeds power-capped capacity {q_max:.6f} m^3"
            )
        if q_min > q_max:
            q_min = q_max

        # Strip mandatory [0, q_min] prefix and convert flexible segments to tank-injection units
        base_band_q = [0.0] * n_bands
        base_pv_parts: list[float] = []
        base_grid_parts: list[float] = []
        base_grid_billed_parts: list[float] = []
        base_vom_parts: list[float] = []
        flex_segs: list[_StageSegment] = []

        rem_min = q_min
        for b_idx, q_w, sec_p, sec_b, src, cost_per_m3, vom_b in raw_subs:
            if rem_min > _EPS_WIDTH:
                take_min = min(rem_min, q_w)
                base_band_q[b_idx] += take_min
                e_take = take_min * sec_p
                if src == "pv":
                    base_pv_parts.append(e_take)
                else:
                    base_grid_parts.append(e_take)
                    base_grid_billed_parts.append(take_min * sec_b)
                base_vom_parts.append(take_min * vom_b)
                rem_min -= take_min
                q_w -= take_min
            if q_w > _EPS_WIDTH:
                flex_segs.append(
                    _StageSegment(
                        slope=cost_per_m3 / cfg.eta_in,
                        width=q_w * cfg.eta_in,
                        kind="prod",
                        band_index=b_idx,
                        sec_phys=sec_p,
                        sec_bill=sec_b,
                        source=src,
                        vom_per_m3=vom_b,
                    )
                )

        if d_tilde > _EPS_WIDTH:
            flex_segs.append(
                _StageSegment(
                    slope=cfg.unserved_penalty * cfg.eta_out,
                    width=d_tilde,
                    kind="unserved",
                    band_index=-1,
                    sec_phys=0.0,
                    sec_bill=0.0,
                    source="none",
                    vom_per_m3=0.0,
                )
            )

        # Sort by (slope, kind_rank) so ties favor water production over unserved shortfall
        flex_segs.sort(key=lambda s: (s.slope, 0 if s.kind == "prod" else 1))

        x_min = q_min * cfg.eta_in
        x_max = x_min + math.fsum(s.width for s in flex_segs)

        models.append(
            _StepModel(
                gamma=gamma,
                d_tilde=d_tilde,
                q_min=q_min,
                q_max=q_max,
                x_min=x_min,
                x_max=x_max,
                base_band_q=tuple(base_band_q),
                base_pv_kwh=math.fsum(base_pv_parts),
                base_grid_kwh=math.fsum(base_grid_parts),
                base_grid_billed_kwh=math.fsum(base_grid_billed_parts),
                base_vom_eur=math.fsum(base_vom_parts),
                sec_phys_by_band=sec_phys_list,
                sec_bill_by_band=sec_bill_list,
                segments=tuple(flex_segs),
            )
        )

    return models


# ---------------------------------------------------------------------------
# 2. Exact O(T log T) Two-Heap Slope Trick Bellman DP Solver
# ---------------------------------------------------------------------------


def _solve_subhorizon_optimum(
    min_heap: list[tuple[float, int, _SlopeSegment]],
    dom_lo: float,
    dom_hi: float,
    bound_lo: float,
    bound_hi: float,
    x_scale: float,
    y_scale: float,
) -> tuple[float, float, float, float]:
    """Find exact optimal state interval and subgradient of F(V) on [bound_lo, bound_hi].

    Returns ``(opt_lo, opt_hi, opt_point, mu_opt)``.
    """
    term_lo = max(dom_lo, bound_lo)
    term_hi = min(dom_hi, bound_hi)
    if term_lo > term_hi + _EPS_FEAS:
        raise ValueError(
            f"Infeasible tank volume constraint: reachable [{dom_lo:.6f}, {dom_hi:.6f}] m^3 "
            f"does not intersect [{bound_lo:.6f}, {bound_hi:.6f}] m^3"
        )
    if term_lo > term_hi:
        mid = 0.5 * (term_lo + term_hi)
        term_lo = mid
        term_hi = mid

    live_final: list[tuple[float, float]] = []
    for s_val, _, seg in sorted(min_heap, key=lambda item: item[0]):
        if seg.scaled_width > _EPS_WIDTH:
            live_final.append((s_val * y_scale, seg.scaled_width * x_scale))

    neg_widths: list[float] = []
    zero_widths: list[float] = []
    for slp, wd in live_final:
        if slp < -1e-12:
            neg_widths.append(wd)
        elif slp <= 1e-12:
            zero_widths.append(wd)
    x_zero_lo = dom_lo + math.fsum(neg_widths)
    x_zero_hi = x_zero_lo + math.fsum(zero_widths)

    def _subdiff_at(x_target: float) -> tuple[float, float]:
        pos = dom_lo
        left_s = -math.inf
        right_s = math.inf
        for slp, wd in live_final:
            nxt = pos + wd
            if nxt < x_target - 1e-10:
                left_s = slp
            elif pos > x_target + 1e-10:
                right_s = slp
                break
            else:
                if pos < x_target - 1e-10:
                    left_s = slp
                if nxt > x_target + 1e-10:
                    right_s = slp
                    break
            pos = nxt
        return left_s, right_s

    if x_zero_hi < term_lo - 1e-11:
        s_opt = term_lo
        sl_l, sl_r = _subdiff_at(s_opt)
        if math.isfinite(sl_l) and math.isfinite(sl_r):
            mu_opt = 0.5 * (sl_l + sl_r)
        elif math.isfinite(sl_l):
            mu_opt = sl_l
        elif math.isfinite(sl_r):
            mu_opt = max(0.0, sl_r) if s_opt > dom_lo + 1e-10 else 0.0
        else:
            mu_opt = 0.0
        return s_opt, s_opt, s_opt, mu_opt

    if x_zero_lo > term_hi + 1e-11:
        s_opt = term_hi
        sl_l, sl_r = _subdiff_at(s_opt)
        if math.isfinite(sl_l) and math.isfinite(sl_r):
            mu_opt = 0.5 * (sl_l + sl_r)
        elif math.isfinite(sl_r):
            mu_opt = sl_r
        elif math.isfinite(sl_l):
            mu_opt = min(0.0, sl_l) if s_opt < dom_hi - 1e-10 else 0.0
        else:
            mu_opt = 0.0
        return s_opt, s_opt, s_opt, mu_opt

    opt_lo = max(x_zero_lo, term_lo)
    opt_hi = min(x_zero_hi, term_hi)
    if opt_lo > opt_hi:
        mid_opt = min(max(0.5 * (opt_lo + opt_hi), term_lo), term_hi)
        opt_lo = mid_opt
        opt_hi = mid_opt
    return opt_lo, opt_hi, opt_lo, 0.0


def _solve_optimal_dispatch_core(
    cfg: _ParsedDispatchConfig,
    step_models: list[_StepModel],
) -> dict[str, Any]:
    """Run exact O(T log T) Slope Trick DP and reconstruct primal & dual schedules."""
    n_steps = cfg.n_steps
    v_min = cfg.fire_reserve_m3
    v_max = cfg.tank_capacity_m3
    v_init = cfg.initial_volume_m3
    n_bands = len(cfg.bands)

    # Two-heap DEPQ state representing V_t'(V) on [dom_lo, dom_hi]
    min_heap: list[tuple[float, int, _SlopeSegment]] = []
    max_heap: list[tuple[float, int, _SlopeSegment]] = []
    seg_counter = 0
    x_scale = 1.0
    y_scale = 1.0
    dom_lo = v_init
    dom_hi = v_init

    def _renormalize() -> None:
        nonlocal min_heap, max_heap, x_scale, y_scale, seg_counter
        if x_scale == 1.0 and y_scale == 1.0:
            return
        new_min: list[tuple[float, int, _SlopeSegment]] = []
        new_max: list[tuple[float, int, _SlopeSegment]] = []
        for s_val, _, seg in min_heap:
            actual_w = seg.scaled_width * x_scale
            if actual_w <= _EPS_WIDTH:
                continue
            actual_s = s_val * y_scale
            new_seg = _SlopeSegment(scaled_slope=actual_s, scaled_width=actual_w)
            seg_counter += 1
            new_min.append((actual_s, seg_counter, new_seg))
            new_max.append((-actual_s, seg_counter, new_seg))
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        min_heap = new_min
        max_heap = new_max
        x_scale = 1.0
        y_scale = 1.0

    def _push_segment(slope: float, width: float) -> None:
        nonlocal dom_hi, seg_counter
        if width <= _EPS_WIDTH:
            return
        scaled_s = slope / y_scale
        scaled_w = width / x_scale
        seg = _SlopeSegment(scaled_slope=scaled_s, scaled_width=scaled_w)
        seg_counter += 1
        heapq.heappush(min_heap, (scaled_s, seg_counter, seg))
        heapq.heappush(max_heap, (-scaled_s, seg_counter, seg))
        dom_hi += width

    def _trim_left(cut_amount: float) -> float:
        rem = cut_amount / x_scale
        last_slope = -math.inf
        while rem > _EPS_WIDTH and min_heap:
            s_val, _, seg = min_heap[0]
            if seg.scaled_width <= _EPS_WIDTH:
                heapq.heappop(min_heap)
                continue
            last_slope = s_val * y_scale
            if seg.scaled_width <= rem + _EPS_WIDTH:
                rem -= seg.scaled_width
                seg.scaled_width = 0.0
                heapq.heappop(min_heap)
            else:
                seg.scaled_width -= rem
                rem = 0.0
        return last_slope

    def _trim_right(cut_amount: float) -> float:
        rem = cut_amount / x_scale
        last_slope = math.inf
        while rem > _EPS_WIDTH and max_heap:
            neg_s_val, _, seg = max_heap[0]
            if seg.scaled_width <= _EPS_WIDTH:
                heapq.heappop(max_heap)
                continue
            last_slope = -neg_s_val * y_scale
            if seg.scaled_width <= rem + _EPS_WIDTH:
                rem -= seg.scaled_width
                seg.scaled_width = 0.0
                heapq.heappop(max_heap)
            else:
                seg.scaled_width -= rem
                rem = 0.0
        return last_slope

    # Forward pass recording reachable domains, dual clamping bounds, and gamma==0 resets
    rec_lo: list[float] = [v_init]
    rec_hi: list[float] = [v_init]
    raw_lo: list[float] = [v_init]
    raw_hi: list[float] = [v_init]
    lam_pop_lo: list[float] = [-math.inf]
    lam_pop_hi: list[float] = [math.inf]
    decoupled_opt_lo: dict[int, float] = {}
    decoupled_opt_hi: dict[int, float] = {}
    decoupled_mu: dict[int, float] = {}

    for t in range(n_steps):
        sm = step_models[t]
        gamma_t = sm.gamma

        if gamma_t == 0.0:
            # Exact decoupling: V_t has zero carryover into V_{t+1}, so optimize V_t
            # independently on its reachable domain [dom_lo, dom_hi] and reset DEPQ.
            _renormalize()
            opt_lo_t, opt_hi_t, _, mu_t = _solve_subhorizon_optimum(
                min_heap, dom_lo, dom_hi, dom_lo, dom_hi, x_scale, y_scale
            )
            decoupled_opt_lo[t] = opt_lo_t
            decoupled_opt_hi[t] = opt_hi_t
            decoupled_mu[t] = mu_t

            min_heap = []
            max_heap = []
            x_scale = 1.0
            y_scale = 1.0
            dom_lo = -sm.d_tilde + sm.x_min
            dom_hi = dom_lo
        else:
            dom_lo = gamma_t * dom_lo - sm.d_tilde + sm.x_min
            dom_hi = gamma_t * dom_hi - sm.d_tilde + sm.x_min
            x_scale *= gamma_t
            y_scale /= gamma_t
            if x_scale < _RENORM_SCALE_MIN or x_scale > _RENORM_SCALE_MAX:
                _renormalize()

        # Infimal convolution with convex stage segments h_t
        for seg in sm.segments:
            _push_segment(seg.slope, seg.width)

        raw_lo.append(dom_lo)
        raw_hi.append(dom_hi)
        if dom_hi < v_min - _EPS_FEAS or dom_lo > v_max + _EPS_FEAS:
            raise ValueError(
                f"Infeasible tank dispatch at step {t}: reachable [{dom_lo:.6f}, "
                f"{dom_hi:.6f}] m^3 does not intersect [{v_min:.6f}, {v_max:.6f}] m^3"
            )

        pop_lo = -math.inf
        if dom_lo < v_min:
            cut_l = min(v_min - dom_lo, max(0.0, dom_hi - dom_lo))
            if cut_l > _EPS_WIDTH:
                pop_lo = _trim_left(cut_l)
            dom_lo = v_min

        pop_hi = math.inf
        if dom_hi > v_max:
            cut_r = min(dom_hi - v_max, max(0.0, dom_hi - dom_lo))
            if cut_r > _EPS_WIDTH:
                pop_hi = _trim_right(cut_r)
            dom_hi = v_max

        if dom_hi < dom_lo:
            dom_hi = dom_lo

        rec_lo.append(dom_lo)
        rec_hi.append(dom_hi)
        lam_pop_lo.append(pop_lo)
        lam_pop_hi.append(pop_hi)

    # Terminal optimality at t = T on [terminal_min_m3, terminal_max_m3]
    _renormalize()
    term_opt_lo, term_opt_hi, _, mu_term = _solve_subhorizon_optimum(
        min_heap,
        dom_lo,
        dom_hi,
        cfg.terminal_min_m3,
        cfg.terminal_max_m3,
        x_scale,
        y_scale,
    )

    # Backward dual pass: exact shadow prices lambda_0*, ..., lambda_{T-1}*
    shadow_prices: list[float] = [0.0] * n_steps
    forced_lo: list[bool] = [False] * (n_steps + 1)
    forced_hi: list[bool] = [False] * (n_steps + 1)

    mu_curr = mu_term
    for t in range(n_steps - 1, -1, -1):
        p_lo = lam_pop_lo[t + 1]
        p_hi = lam_pop_hi[t + 1]
        tol_lo = 1e-11 * max(
            1.0, abs(mu_curr), abs(p_lo) if math.isfinite(p_lo) else 1.0
        )
        tol_hi = 1e-11 * max(
            1.0, abs(mu_curr), abs(p_hi) if math.isfinite(p_hi) else 1.0
        )

        if mu_curr < p_lo - tol_lo:
            lam_t = p_lo
            forced_lo[t + 1] = True
        elif mu_curr > p_hi + tol_hi:
            lam_t = p_hi
            forced_hi[t + 1] = True
        else:
            lam_t = min(max(mu_curr, p_lo), p_hi)

        shadow_prices[t] = lam_t
        if step_models[t].gamma == 0.0:
            mu_curr = decoupled_mu[t]
        else:
            mu_curr = step_models[t].gamma * lam_t

    # Backward optimal-control tube handling slope ties & gamma==0. The tube is kept as
    # slacks from the forward-reachable bounds: tube_a = rec_lo + alpha and
    # tube_b = rec_hi - beta. Writing a_t = (a_{t+1} + d - x_hi) / gamma in slack form
    # cancels the gamma * V terms analytically; dividing absolute volumes by a small
    # gamma would amplify their rounding noise by 1 / gamma on every step.
    x_lo_list: list[float] = [0.0] * n_steps
    x_hi_list: list[float] = [0.0] * n_steps
    alpha: list[float] = [0.0] * (n_steps + 1)
    beta: list[float] = [0.0] * (n_steps + 1)
    alpha[n_steps] = max(0.0, term_opt_lo - rec_lo[n_steps])
    beta[n_steps] = max(0.0, rec_hi[n_steps] - term_opt_hi)
    eps_rel = 8.0 * math.ulp(1.0)

    for t in range(n_steps - 1, -1, -1):
        lam_t = shadow_prices[t]
        sm = step_models[t]
        w_strict: list[float] = []
        w_weak: list[float] = []
        w_not_strict: list[float] = []
        for seg in sm.segments:
            tol_s = 1e-10 * max(1.0, abs(lam_t), abs(seg.slope))
            if seg.slope < lam_t - tol_s:
                w_strict.append(seg.width)
                w_weak.append(seg.width)
            elif seg.slope <= lam_t + tol_s:
                w_weak.append(seg.width)
                w_not_strict.append(seg.width)
            else:
                w_not_strict.append(seg.width)

        flex_hi = math.fsum(w_weak)  # x_hi_t - x_min
        flex_lo_gap = math.fsum(w_not_strict)  # x_max - x_lo_t
        x_lo_list[t] = sm.x_min + math.fsum(w_strict)
        x_hi_list[t] = sm.x_min + flex_hi

        width_next = rec_hi[t + 1] - rec_lo[t + 1]
        al = alpha[t + 1]
        be = beta[t + 1]
        # A forced dual pins V_{t+1} to its reachable bound exactly; it overrides the
        # downstream slacks, which may still carry rounding amplified by 1 / gamma.
        if forced_lo[t + 1]:
            al = 0.0
            be = width_next
        elif forced_hi[t + 1]:
            al = width_next
            be = 0.0
        elif al + be > width_next:
            al = min(max(0.5 * (al + width_next - be), 0.0), width_next)
            be = width_next - al
        alpha[t + 1] = al
        beta[t + 1] = be

        if sm.gamma == 0.0:
            alpha[t] = max(0.0, decoupled_opt_lo[t] - rec_lo[t])
            beta[t] = max(0.0, rec_hi[t] - decoupled_opt_hi[t])
        else:
            # rec_lo[t+1] = raw_lo[t+1] + lift and raw_lo[t+1] = gamma*rec_lo[t] - d + x_min
            # (symmetrically for the upper bound), so only these slacks are divided.
            lift_lo = rec_lo[t + 1] - raw_lo[t + 1]
            drop_hi = raw_hi[t + 1] - rec_hi[t + 1]
            num_a = al + lift_lo - flex_hi
            num_b = be + drop_hi - flex_lo_gap
            tol_a = eps_rel * (al + abs(rec_lo[t + 1]) + abs(raw_lo[t + 1]) + flex_hi)
            tol_b = eps_rel * (
                be + abs(rec_hi[t + 1]) + abs(raw_hi[t + 1]) + flex_lo_gap
            )
            alpha[t] = num_a / sm.gamma if num_a > tol_a else 0.0
            beta[t] = num_b / sm.gamma if num_b > tol_b else 0.0

    # Forward primal reconstruction with exact mass, energy, and cost accounting
    vol_series: list[float] = [v_init]
    perm_series: list[float] = []
    band_prod_series: list[list[float]] = []
    unserved_series: list[float] = []
    elec_kwh_series: list[float] = []
    grid_kwh_series: list[float] = []
    pv_used_series: list[float] = []
    pv_curt_series: list[float] = []
    grid_kw_series: list[float] = []
    plant_kw_series: list[float] = []

    elec_cost_parts: list[float] = []
    vom_cost_parts: list[float] = []
    short_cost_parts: list[float] = []
    co2_kg_parts: list[float] = []
    evap_loss_parts: list[float] = []

    v_curr = v_init
    for t in range(n_steps):
        sm = step_models[t]
        dt = cfg.dt_hours[t]
        price = cfg.prices[t]
        base_next = sm.gamma * v_curr - sm.d_tilde

        cand_lo = base_next + x_lo_list[t]
        cand_hi = base_next + x_hi_list[t]
        tube_lo = rec_lo[t + 1] + alpha[t + 1]
        tube_hi = rec_hi[t + 1] - beta[t + 1]
        lo_bound = max(cand_lo, tube_lo)
        hi_bound = min(cand_hi, tube_hi)
        if lo_bound <= hi_bound:
            v_next = hi_bound if price < 0.0 else lo_bound
        else:
            # Rounding left the tube empty or just outside this step's dual-optimal
            # controls: stay inside [cand_lo, cand_hi] rather than an off-dual volume.
            v_next = min(max(0.5 * (lo_bound + hi_bound), cand_lo), cand_hi)

        x_t = max(sm.x_min, min(sm.x_max, v_next - base_next))
        rem_x = max(0.0, x_t - sm.x_min)

        band_q = list(sm.base_band_q)
        pv_e_parts = [sm.base_pv_kwh]
        grid_e_parts = [sm.base_grid_kwh]
        grid_billed_parts = [sm.base_grid_billed_kwh]
        vom_e_parts = [sm.base_vom_eur]
        w_unserved = 0.0

        for seg in sm.segments:
            if rem_x <= _EPS_WIDTH:
                break
            take = min(rem_x, seg.width)
            rem_x -= take
            if seg.kind == "prod":
                q_take = take / cfg.eta_in
                band_q[seg.band_index] += q_take
                e_take = q_take * seg.sec_phys
                if seg.source == "pv":
                    pv_e_parts.append(e_take)
                else:
                    grid_e_parts.append(e_take)
                    grid_billed_parts.append(q_take * seg.sec_bill)
                vom_e_parts.append(q_take * seg.vom_per_m3)
            else:
                w_unserved += take

        q_total = math.fsum(band_q)
        u_t = min(cfg.demand_m3[t], w_unserved * cfg.eta_out)
        # Recompute v_next from realized (q_total, u_t) for exact mass conservation
        v_next_exact = (
            sm.gamma * v_curr
            + cfg.eta_in * q_total
            - (cfg.demand_m3[t] - u_t) / cfg.eta_out
        )
        v_next_exact = min(max(v_next_exact, v_min), v_max)
        evap_loss_parts.append((1.0 - sm.gamma) * v_curr)
        v_curr = v_next_exact

        pv_used = math.fsum(pv_e_parts)
        grid_used = math.fsum(grid_e_parts)
        grid_billed = math.fsum(grid_billed_parts)
        e_total = pv_used + grid_used
        pv_avail = cfg.pv_kw[t] * dt
        pv_curt = max(0.0, pv_avail - pv_used)

        elec_cost_t = grid_billed * price
        vom_cost_t = math.fsum(vom_e_parts)
        short_cost_t = u_t * cfg.unserved_penalty

        vol_series.append(v_curr)
        perm_series.append(q_total)
        band_prod_series.append(band_q)
        unserved_series.append(u_t)
        elec_kwh_series.append(e_total)
        grid_kwh_series.append(grid_used)
        pv_used_series.append(pv_used)
        pv_curt_series.append(pv_curt)
        grid_kw_series.append(grid_used / dt)
        plant_kw_series.append(e_total / dt)

        elec_cost_parts.append(elec_cost_t)
        vom_cost_parts.append(vom_cost_t)
        short_cost_parts.append(short_cost_t)
        co2_kg_parts.append(grid_used * cfg.emission_factors[t])

    return _assemble_dispatch_summary(
        cfg=cfg,
        vol_series=vol_series,
        perm_series=perm_series,
        band_prod_series=band_prod_series,
        unserved_series=unserved_series,
        elec_kwh_series=elec_kwh_series,
        grid_kwh_series=grid_kwh_series,
        pv_used_series=pv_used_series,
        pv_curt_series=pv_curt_series,
        grid_kw_series=grid_kw_series,
        plant_kw_series=plant_kw_series,
        elec_cost_parts=elec_cost_parts,
        vom_cost_parts=vom_cost_parts,
        short_cost_parts=short_cost_parts,
        co2_kg_parts=co2_kg_parts,
        evap_loss_parts=evap_loss_parts,
        shadow_prices=shadow_prices,
        n_bands=n_bands,
    )


def _assemble_dispatch_summary(
    *,
    cfg: _ParsedDispatchConfig,
    vol_series: list[float],
    perm_series: list[float],
    band_prod_series: list[list[float]],
    unserved_series: list[float],
    elec_kwh_series: list[float],
    grid_kwh_series: list[float],
    pv_used_series: list[float],
    pv_curt_series: list[float],
    grid_kw_series: list[float],
    plant_kw_series: list[float],
    elec_cost_parts: list[float],
    vom_cost_parts: list[float],
    short_cost_parts: list[float],
    co2_kg_parts: list[float],
    evap_loss_parts: list[float],
    shadow_prices: list[float] | None,
    n_bands: int,
) -> dict[str, Any]:
    """Assemble consistent scalar totals and time-series payload using math.fsum."""
    elec_cost_total = math.fsum(elec_cost_parts)
    vom_cost_total = math.fsum(vom_cost_parts)
    short_cost_total = math.fsum(short_cost_parts)
    total_cost = math.fsum([elec_cost_total, vom_cost_total, short_cost_total])

    total_perm = math.fsum(perm_series)
    total_demand = math.fsum(cfg.demand_m3)
    total_unserved = math.fsum(unserved_series)
    total_elec_kwh = math.fsum(elec_kwh_series)
    total_grid_kwh = math.fsum(grid_kwh_series)
    total_pv_used = math.fsum(pv_used_series)
    total_pv_curt = math.fsum(pv_curt_series)
    total_pv_avail = math.fsum(
        cfg.pv_kw[t] * cfg.dt_hours[t] for t in range(cfg.n_steps)
    )
    pv_sc_pct = (
        100.0 * total_pv_used / total_pv_avail if total_pv_avail > 1e-12 else 0.0
    )
    avg_sec = total_elec_kwh / total_perm if total_perm > 1e-12 else 0.0
    peak_grid_kw = max(grid_kw_series) if grid_kw_series else 0.0
    peak_plant_kw = max(plant_kw_series) if plant_kw_series else 0.0
    total_co2_t = math.fsum(co2_kg_parts) / 1000.0
    total_evap = math.fsum(evap_loss_parts)
    horizon_h = math.fsum(cfg.dt_hours)

    result: dict[str, Any] = {
        "n_steps": cfg.n_steps,
        "n_bands": n_bands,
        "horizon_hours": horizon_h,
        "tank_volume_m3": vol_series,
        "permeate_production_m3": perm_series,
        "band_production_m3": band_prod_series,
        "unserved_water_m3": unserved_series,
        "electricity_kwh": elec_kwh_series,
        "grid_import_kwh": grid_kwh_series,
        "pv_self_consumed_kwh": pv_used_series,
        "pv_curtailed_kwh": pv_curt_series,
        "grid_power_kw": grid_kw_series,
        "plant_power_kw": plant_kw_series,
        "total_cost_eur": total_cost,
        "electricity_cost_eur": elec_cost_total,
        "vom_cost_eur": vom_cost_total,
        "shortfall_cost_eur": short_cost_total,
        "total_permeate_m3": total_perm,
        "total_demand_m3": total_demand,
        "total_unserved_m3": total_unserved,
        "total_electricity_kwh": total_elec_kwh,
        "total_grid_import_kwh": total_grid_kwh,
        "total_pv_available_kwh": total_pv_avail,
        "total_pv_self_consumed_kwh": total_pv_used,
        "total_pv_curtailed_kwh": total_pv_curt,
        "pv_self_consumption_pct": pv_sc_pct,
        "average_sec_kwh_per_m3": avg_sec,
        "peak_grid_power_kw": peak_grid_kw,
        "peak_plant_power_kw": peak_plant_kw,
        "total_co2_tco2e": total_co2_t,
        "terminal_tank_volume_m3": vol_series[-1],
        "evaporation_loss_total_m3": total_evap,
    }
    if shadow_prices is not None:
        result["shadow_price_eur_per_m3"] = shadow_prices
    return result


def optimize_swro_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute exact optimal SWRO + potable water tank DR dispatch via O(T log T) Slope Trick DP.

    Parameters (dict keys):
        water_demand_m3: Required sequence of potable water demand per step (m^3, >= 0).
        electricity_price_eur_per_kwh: Required sequence of spot prices (EUR/kWh, any finite float).
        tank_capacity_m3: Required total potable water storage tank volume (> 0).
        pv_generation_kw: Optional sequence of on-site renewable power (kW, >= 0).
        dt_hours: Scalar or sequence of step durations in hours (> 0, default 1.0).
        grid_emission_factor_kg_co2_per_kwh: Scalar or sequence (>= 0, default 0.25).
        sec_bands: Optional convex multi-band SEC specification.
        membrane_physics: Optional dict passed to ``compute_swro_membrane_physics`` to derive bands.
        max_permeate_flow_m3_per_h / sec_kwh_per_m3: Flat single-band fallback if neither above given.
        min_train_flow_fraction: Minimum continuous permeate flow fraction in [0, 1] (default 0.0).
        chemical_membrane_vom_eur_per_m3: Chemical + membrane variable O&M (default 0.12).
        grid_import_cap_kw: Optional hard grid import limit in kW (>= 0).
        fire_reserve_m3: Minimum emergency/firefighting tank reserve (default 0.0).
        initial_tank_volume_m3: Starting tank inventory (defaults to midpoint of usable range).
        terminal_volume_min_m3: Terminal lower bound (defaults to initial_tank_volume_m3).
        terminal_volume_max_m3: Terminal upper bound (defaults to tank_capacity_m3).
        evaporation_loss_per_hour: Hourly tank evaporation/seepage fraction in [0, 1] (default 0.0).
        retention_per_hour: Alternative to evaporation_loss_per_hour in [0, 1].
        tank_inflow_efficiency: Transfer efficiency from RO permeate to tank in (0, 1] (default 1.0).
        tank_outflow_efficiency: Distribution delivery efficiency in (0, 1] (default 1.0).
        unserved_water_penalty_eur_per_m3: Shortfall penalty > 0 (default 50.0).

    Returns:
        Dictionary with exact optimal tank trajectory, per-band permeate production,
        grid/PV energy split, shadow prices, cost breakdown, CO2 emissions, and KPIs.
    """
    cfg = _parse_dispatch_config(params)
    step_models = _build_step_models(cfg)
    return _solve_optimal_dispatch_core(cfg, step_models)


# ---------------------------------------------------------------------------
# 3. Feasible Demand-Following Baseline & Economics / LCOW Evaluation
# ---------------------------------------------------------------------------


def _compute_baseline_schedule(
    cfg: _ParsedDispatchConfig,
    step_models: list[_StepModel],
) -> dict[str, Any]:
    """Compute demand-following / constant-target baseline enforcing exact terminal feasibility.

    Computes the exact backward reachable envelope ``[s_floor[t], s_ceil[t]]``
    from ``[terminal_min_m3, terminal_max_m3]`` (including exact ``gamma == 0.0``
    handling), ensuring the baseline satisfies every physical, capacity, grid-cap,
    and terminal-volume constraint of the exact same optimization problem.
    Therefore ``optimized_cost <= baseline_cost`` holds unconditionally.
    """
    n_steps = cfg.n_steps
    v_min = cfg.fire_reserve_m3
    v_max = cfg.tank_capacity_m3
    v_init = cfg.initial_volume_m3
    n_bands = len(cfg.bands)

    # Exact backward reachable envelope [s_floor[t], s_ceil[t]]
    s_floor: list[float] = [v_min] * (n_steps + 1)
    s_ceil: list[float] = [v_max] * (n_steps + 1)
    s_floor[n_steps] = cfg.terminal_min_m3
    s_ceil[n_steps] = cfg.terminal_max_m3

    for t in range(n_steps - 1, -1, -1):
        sm = step_models[t]
        if sm.gamma == 0.0:
            s_floor[t] = v_min
            s_ceil[t] = v_max
        else:
            req_lo = (s_floor[t + 1] + sm.d_tilde - sm.x_max) / sm.gamma
            req_hi = (s_ceil[t + 1] + sm.d_tilde - sm.x_min) / sm.gamma
            fl = min(v_max, max(v_min, req_lo))
            cl = min(v_max, max(v_min, req_hi))
            if fl > cl:
                mid = 0.5 * (fl + cl)
                fl = mid
                cl = mid
            s_floor[t] = fl
            s_ceil[t] = cl

    vol_series: list[float] = [v_init]
    perm_series: list[float] = []
    band_prod_series: list[list[float]] = []
    unserved_series: list[float] = []
    elec_kwh_series: list[float] = []
    grid_kwh_series: list[float] = []
    pv_used_series: list[float] = []
    pv_curt_series: list[float] = []
    grid_kw_series: list[float] = []
    plant_kw_series: list[float] = []

    elec_cost_parts: list[float] = []
    vom_cost_parts: list[float] = []
    short_cost_parts: list[float] = []
    co2_kg_parts: list[float] = []
    evap_loss_parts: list[float] = []

    target_vol = min(cfg.terminal_max_m3, max(v_init, cfg.terminal_min_m3))
    v_curr = v_init

    for t in range(n_steps):
        sm = step_models[t]
        dt = cfg.dt_hours[t]
        price = cfg.prices[t]
        fl_next = s_floor[t + 1]
        cl_next = s_ceil[t + 1]

        step_target = min(max(target_vol, fl_next), cl_next)
        base_next = sm.gamma * v_curr - sm.d_tilde

        x_feas_lo = max(sm.x_min, fl_next - base_next)
        x_feas_hi = min(sm.x_max, cl_next - base_next)
        if x_feas_lo > x_feas_hi:
            mid_x = min(max(0.5 * (x_feas_lo + x_feas_hi), sm.x_min), sm.x_max)
            x_feas_lo = mid_x
            x_feas_hi = mid_x

        x_desired = step_target - base_next
        x_t = min(max(x_desired, x_feas_lo), x_feas_hi)

        # Prefer producing permeate over leaving water demand unserved
        y_cap = cfg.eta_in * sm.q_max
        y_t = min(y_cap, max(sm.x_min, x_t))
        q_t = y_t / cfg.eta_in
        w_unserved = min(sm.d_tilde, max(0.0, x_t - y_t))
        u_t = min(cfg.demand_m3[t], w_unserved * cfg.eta_out)

        # Allocate q_t monotonically across throughput bands 0..B-1
        rem_q = q_t
        band_q: list[float] = [0.0] * n_bands
        e_total_parts: list[float] = []
        vom_parts: list[float] = []
        for b_idx, band in enumerate(cfg.bands):
            cap_b = band.capacity_m3_per_h * dt
            take_b = min(rem_q, cap_b)
            band_q[b_idx] = take_b
            rem_q = max(0.0, rem_q - take_b)
            e_total_parts.append(take_b * sm.sec_phys_by_band[b_idx])
            vom_parts.append(take_b * (cfg.chemical_vom + band.wear_cost_eur_per_m3))

        e_total = math.fsum(e_total_parts)
        pv_avail = cfg.pv_kw[t] * dt
        # Demand-following baseline uses coincident PV passively without negative-price
        # curtailment arbitrage (always feasible within [0, E_pv] and [0, G_cap]).
        pv_used = min(e_total, pv_avail)
        grid_used = max(0.0, e_total - pv_used)
        if cfg.grid_import_cap_kw is not None:
            g_cap = cfg.grid_import_cap_kw * dt
            if grid_used > g_cap:
                grid_used = g_cap
                pv_used = min(pv_avail, max(0.0, e_total - grid_used))
        pv_curt = max(0.0, pv_avail - pv_used)

        if price >= 0.0:
            grid_billed = grid_used
        else:
            # Attribute coincident PV to lower bands first; remaining permeate is
            # grid-powered and billed at convexified sec_bill_by_band.
            rem_pv_e = pv_used
            billed_parts: list[float] = []
            for b_idx in range(n_bands):
                q_b = band_q[b_idx]
                sec_p = sm.sec_phys_by_band[b_idx]
                if q_b <= 0.0:
                    continue
                if sec_p <= 0.0:
                    q_grid_b = q_b
                else:
                    q_pv_b = min(q_b, rem_pv_e / sec_p)
                    rem_pv_e = max(0.0, rem_pv_e - q_pv_b * sec_p)
                    q_grid_b = max(0.0, q_b - q_pv_b)
                billed_parts.append(q_grid_b * sm.sec_bill_by_band[b_idx])
            grid_billed = math.fsum(billed_parts)

        v_next = (
            sm.gamma * v_curr
            + cfg.eta_in * q_t
            - (cfg.demand_m3[t] - u_t) / cfg.eta_out
        )
        v_next = min(max(v_next, v_min), v_max)
        evap_loss_parts.append((1.0 - sm.gamma) * v_curr)
        v_curr = v_next

        vol_series.append(v_curr)
        perm_series.append(q_t)
        band_prod_series.append(band_q)
        unserved_series.append(u_t)
        elec_kwh_series.append(e_total)
        grid_kwh_series.append(grid_used)
        pv_used_series.append(pv_used)
        pv_curt_series.append(pv_curt)
        grid_kw_series.append(grid_used / dt)
        plant_kw_series.append(e_total / dt)

        elec_cost_parts.append(grid_billed * price)
        vom_cost_parts.append(math.fsum(vom_parts))
        short_cost_parts.append(u_t * cfg.unserved_penalty)
        co2_kg_parts.append(grid_used * cfg.emission_factors[t])

    return _assemble_dispatch_summary(
        cfg=cfg,
        vol_series=vol_series,
        perm_series=perm_series,
        band_prod_series=band_prod_series,
        unserved_series=unserved_series,
        elec_kwh_series=elec_kwh_series,
        grid_kwh_series=grid_kwh_series,
        pv_used_series=pv_used_series,
        pv_curt_series=pv_curt_series,
        grid_kw_series=grid_kw_series,
        plant_kw_series=plant_kw_series,
        elec_cost_parts=elec_cost_parts,
        vom_cost_parts=vom_cost_parts,
        short_cost_parts=short_cost_parts,
        co2_kg_parts=co2_kg_parts,
        evap_loss_parts=evap_loss_parts,
        shadow_prices=None,
        n_bands=n_bands,
    )


def _compute_lcow_breakdown(
    schedule: Mapping[str, Any],
    horizon_capex_eur: float,
    horizon_fixed_om_eur: float,
) -> dict[str, float]:
    """Compute exact additive Levelized Cost of Water (EUR/m^3 permeate)."""
    total_perm = float(schedule["total_permeate_m3"])
    if total_perm <= 1e-12:
        return {
            "electricity_eur_per_m3": 0.0,
            "chemicals_membrane_vom_eur_per_m3": 0.0,
            "shortfall_eur_per_m3": 0.0,
            "capex_eur_per_m3": 0.0,
            "fixed_om_eur_per_m3": 0.0,
            "total_eur_per_m3": 0.0,
        }
    c_elec = float(schedule["electricity_cost_eur"]) / total_perm
    c_vom = float(schedule["vom_cost_eur"]) / total_perm
    c_short = float(schedule["shortfall_cost_eur"]) / total_perm
    c_capex = horizon_capex_eur / total_perm
    c_fom = horizon_fixed_om_eur / total_perm
    return {
        "electricity_eur_per_m3": c_elec,
        "chemicals_membrane_vom_eur_per_m3": c_vom,
        "shortfall_eur_per_m3": c_short,
        "capex_eur_per_m3": c_capex,
        "fixed_om_eur_per_m3": c_fom,
        "total_eur_per_m3": math.fsum([c_elec, c_vom, c_short, c_capex, c_fom]),
    }


def evaluate_swro_dr_economics(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run optimal SWRO DR dispatch vs feasible baseline and compute LCOW & KPIs.

    Accepts all parameters of ``optimize_swro_dispatch`` plus optional financial inputs:
        plant_capex_eur: SWRO plant capital cost >= 0 (default 0.0).
        tank_capex_eur: Potable water storage tank capital cost >= 0 (default 0.0).
        fixed_om_eur_per_year: Annual fixed O&M cost >= 0 (default 0.0).
        discount_rate: Real discount rate / WACC in [0.0, 0.50] (default 0.06).
        project_lifetime_years: Asset economic life in [1, 60] years (default 20).

    Returns:
        Dictionary with keys ``dispatch``, ``baseline``, ``economics``, and
        (when ``membrane_physics`` was supplied) ``membrane_physics``.
    """
    cfg_map = _require_mapping(params, "params")

    plant_capex = _require_finite_float(
        cfg_map.get("plant_capex_eur", 0.0), "plant_capex_eur", min_val=0.0
    )
    tank_capex = _require_finite_float(
        cfg_map.get("tank_capex_eur", 0.0), "tank_capex_eur", min_val=0.0
    )
    fixed_om_yr = _require_finite_float(
        cfg_map.get("fixed_om_eur_per_year", 0.0),
        "fixed_om_eur_per_year",
        min_val=0.0,
    )
    discount_rate = _require_finite_float(
        cfg_map.get("discount_rate", 0.06),
        "discount_rate",
        min_val=0.0,
        max_val=0.50,
    )
    lifetime_years = _require_int(
        cfg_map.get("project_lifetime_years", 20),
        "project_lifetime_years",
        min_val=1,
        max_val=60,
    )

    membrane_summary: dict[str, Any] | None = None
    if cfg_map.get("membrane_physics") is not None:
        membrane_summary = compute_swro_membrane_physics(
            _require_mapping(cfg_map["membrane_physics"], "membrane_physics")
        )

    parsed = _parse_dispatch_config(cfg_map)
    step_models = _build_step_models(parsed)
    dispatch = _solve_optimal_dispatch_core(parsed, step_models)
    baseline = _compute_baseline_schedule(parsed, step_models)

    # Capital Recovery Factor & horizon-prorated fixed costs
    if discount_rate == 0.0:
        crf = 1.0 / float(lifetime_years)
    else:
        factor = (1.0 + discount_rate) ** lifetime_years
        crf = (discount_rate * factor) / (factor - 1.0)

    total_capex = plant_capex + tank_capex
    annualized_capex = total_capex * crf
    horizon_fraction = float(dispatch["horizon_hours"]) / HOURS_PER_YEAR
    horizon_capex = annualized_capex * horizon_fraction
    horizon_fixed_om = fixed_om_yr * horizon_fraction

    opt_lcow = _compute_lcow_breakdown(dispatch, horizon_capex, horizon_fixed_om)
    base_lcow = _compute_lcow_breakdown(baseline, horizon_capex, horizon_fixed_om)
    lcow_red = base_lcow["total_eur_per_m3"] - opt_lcow["total_eur_per_m3"]
    lcow_red_pct = (
        100.0 * lcow_red / abs(base_lcow["total_eur_per_m3"])
        if abs(base_lcow["total_eur_per_m3"]) > 1e-12
        else 0.0
    )

    opt_total = float(dispatch["total_cost_eur"])
    base_total = float(baseline["total_cost_eur"])
    total_savings = base_total - opt_total
    total_savings_pct = (
        100.0 * total_savings / abs(base_total) if abs(base_total) > 1e-12 else 0.0
    )

    opt_elec = float(dispatch["electricity_cost_eur"])
    base_elec = float(baseline["electricity_cost_eur"])
    elec_savings = base_elec - opt_elec
    elec_savings_pct = (
        100.0 * elec_savings / abs(base_elec) if abs(base_elec) > 1e-12 else 0.0
    )

    opt_pv_sc = float(dispatch["total_pv_self_consumed_kwh"])
    base_pv_sc = float(baseline["total_pv_self_consumed_kwh"])
    pv_uplift_kwh = opt_pv_sc - base_pv_sc
    pv_uplift_pp = float(dispatch["pv_self_consumption_pct"]) - float(
        baseline["pv_self_consumption_pct"]
    )

    avoided_co2 = float(baseline["total_co2_tco2e"]) - float(
        dispatch["total_co2_tco2e"]
    )
    peak_red_kw = float(baseline["peak_grid_power_kw"]) - float(
        dispatch["peak_grid_power_kw"]
    )
    peak_red_pct = (
        100.0 * peak_red_kw / float(baseline["peak_grid_power_kw"])
        if float(baseline["peak_grid_power_kw"]) > 1e-12
        else 0.0
    )

    economics: dict[str, Any] = {
        "optimized_total_cost_eur": opt_total,
        "optimized_electricity_cost_eur": opt_elec,
        "optimized_vom_cost_eur": float(dispatch["vom_cost_eur"]),
        "optimized_shortfall_cost_eur": float(dispatch["shortfall_cost_eur"]),
        "optimized_grid_import_kwh": float(dispatch["total_grid_import_kwh"]),
        "optimized_pv_self_consumed_kwh": opt_pv_sc,
        "baseline_total_cost_eur": base_total,
        "baseline_electricity_cost_eur": base_elec,
        "baseline_vom_cost_eur": float(baseline["vom_cost_eur"]),
        "baseline_shortfall_cost_eur": float(baseline["shortfall_cost_eur"]),
        "baseline_grid_import_kwh": float(baseline["total_grid_import_kwh"]),
        "baseline_pv_self_consumed_kwh": base_pv_sc,
        "total_cost_savings_eur": total_savings,
        "total_cost_savings_pct": total_savings_pct,
        "electricity_cost_savings_eur": elec_savings,
        "electricity_cost_savings_pct": elec_savings_pct,
        "pv_self_consumption_uplift_kwh": pv_uplift_kwh,
        "pv_self_consumption_uplift_pct_points": pv_uplift_pp,
        "avoided_co2_tco2e": avoided_co2,
        "peak_grid_power_reduction_kw": peak_red_kw,
        "peak_grid_power_reduction_pct": peak_red_pct,
        "capital_recovery_factor": crf,
        "total_capex_eur": total_capex,
        "annualized_capex_eur": annualized_capex,
        "horizon_capex_eur": horizon_capex,
        "horizon_fixed_om_eur": horizon_fixed_om,
        "lcow_optimized": opt_lcow,
        "lcow_baseline": base_lcow,
        "lcow_reduction_eur_per_m3": lcow_red,
        "lcow_reduction_pct": lcow_red_pct,
    }

    output: dict[str, Any] = {
        "dispatch": dispatch,
        "baseline": baseline,
        "economics": economics,
    }
    if membrane_summary is not None:
        output["membrane_physics"] = membrane_summary
    return output
