"""Cross-border Flow-Based Market Coupling (FBMC) zonal clearing simulator.

Pure calculation module (stdlib-only, no DB/network/I/O side effects, dict in /
dict out, ``math.fsum`` for all floating-point summations).

Implements Central Western European (Core CCR: NL, BE, DE-LU, FR, AT) and
Nordic EUPHEMIA-style Flow-Based Market Coupling:

1. **FBMC Domain & EU Clean Energy Package Art. 16(8) 70% minRAM Validation**:
   Validates zones, optional net-position bounds, CNEC PTDF rows, thermal limits
   ``F_max``, reference flows ``F_ref``, Flow Reliability Margin ``FRM``, Final
   Adjustment Value ``FAV``, exact ``RAM = F_max - F_ref - FRM + FAV``, 70%
   minRAM compliance (``RAM / F_max >= 0.70``), and minRAM uplift
   ``max(RAM, 0.70 * F_max)``.
2. **Exact Pure-Stdlib Bounded-Variable Revised Simplex LP Clearing**:
   Maximizes total social welfare subject to zonal energy balance, system
   net-position balance (``sum_z NP_z = 0``), CNEC flow-based limits
   (``sum_z PTDF_{c,z} * NP_z <= RAM_c``), and optional bilateral/external
   net-position bounds ``[NP_min,z, NP_max,z]`` via Phase-I/Phase-II Revised
   Simplex with Bland's anti-cycling rule. Recovers exact zonal clearing prices
   ``lambda_z``, CNEC shadow prices ``mu_c >= 0``, binding CNECs, price-spread
   identities, and congestion rent allocation.
3. **Multi-Period Coupled vs Isolated (Autarky) & 70% minRAM KPIs**:
   Evaluates hourly / multi-MTU horizons comparing isolated zonal autarky,
   actual-RAM FBMC coupling, and 70% minRAM-enforced FBMC coupling.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level regulatory and numerical constants (SDAC / EU CEP Art. 16(8))
# ---------------------------------------------------------------------------
_DEFAULT_PRICE_FLOOR_EUR_MWH: float = -500.0
_DEFAULT_PRICE_CAP_EUR_MWH: float = 4000.0
_DEFAULT_MINRAM_FRACTION: float = 0.70
_DEFAULT_MTU_HOURS: float = 1.0

_RAM_CONSISTENCY_TOL: float = 1e-6
_MINRAM_COMPLIANCE_TOL: float = 1e-12
_PRICE_CONVERGENCE_TOL: float = 1e-6
_BINDING_SLACK_TOL: float = 1e-7
_PRICE_SETTING_DUAL_TOL: float = 1e-9

_PIVOT_TOL: float = 1e-11
_FEAS_TOL: float = 1e-10
_PHASE1_INFEAS_TOL: float = 1e-8
_REFACTOR_INTERVAL: int = 32
_BLAND_DEGENERATE_THRESHOLD: int = 5
# Per-phase iteration cap: max(floor, per_dimension * (n_vars + m)). Every
# accepted bid step costs at least one bound flip or basis entry, so a fixed
# cap would silently truncate large order books.
_SIMPLEX_ITERATION_CAP_FLOOR: int = 20000
_SIMPLEX_ITERATIONS_PER_DIMENSION: int = 10

_STATUS_LOWER: int = 0
_STATUS_UPPER: int = 1
_STATUS_BASIC: int = 2
_STATUS_FIXED: int = 3


class _SingularBasisError(Exception):
    """Internal exception raised when a simplex basis matrix is singular."""


# ---------------------------------------------------------------------------
# Internal normalized data structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _ZoneSpec:
    zone_id: str
    np_min_mw: float | None
    np_max_mw: float | None


@dataclass(frozen=True)
class _BidSpec:
    bid_id: str
    zone_idx: int
    price_eur_mwh: float
    quantity_mw: float


@dataclass(frozen=True)
class _CnecSpec:
    cnec_id: str
    ptdf: tuple[float, ...]
    f_max_mw: float | None
    f_ref_mw: float
    frm_mw: float
    fav_mw: float
    raw_ram_mw: float
    ram_mw: float
    presolved: bool
    minram_floor_mw: float | None
    minram_ratio: float | None
    minram_compliant: bool | None
    minram_uplift_mw: float | None


@dataclass(frozen=True)
class _ValidatedMarket:
    zones: tuple[_ZoneSpec, ...]
    zone_index: dict[str, int]
    cnecs: tuple[_CnecSpec, ...]
    supply_by_zone: tuple[tuple[_BidSpec, ...], ...]
    demand_by_zone: tuple[tuple[_BidSpec, ...], ...]
    mtu_hours: float
    price_floor_eur_mwh: float
    price_cap_eur_mwh: float
    minram_fraction: float
    enforce_minram: bool


@dataclass(frozen=True)
class _LPSolution:
    status: str  # "optimal" | "infeasible" | "iteration_limit"
    primal: tuple[float, ...]
    duals: tuple[float, ...]
    reduced_costs: tuple[float, ...]
    objective: float
    phase1_iterations: int
    phase2_iterations: int
    primal_residual: float
    dual_residual: float
    used_bland_rule: bool
    infeasible_reason: str | None


# ---------------------------------------------------------------------------
# Scalar validation helpers
# ---------------------------------------------------------------------------
def _require_finite_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{field_name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return result


def _optional_finite_float(value: Any, field_name: str) -> float | None:
    if value is None:
        return None
    return _require_finite_float(value, field_name)


def _require_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _validate_zones(
    raw_zones: Any,
    raw_np_bounds: Any = None,
) -> tuple[tuple[_ZoneSpec, ...], dict[str, int]]:
    if not isinstance(raw_zones, list) or not raw_zones:
        raise ValueError("zones must be a non-empty list")

    np_bounds_map: dict[str, dict[str, Any]] = {}
    if raw_np_bounds is not None:
        if not isinstance(raw_np_bounds, dict):
            raise ValueError("np_bounds must be a dict mapping zone_id to bounds")
        for key, val in raw_np_bounds.items():
            zone_key = _require_non_empty_str(key, "np_bounds key")
            if not isinstance(val, dict):
                raise ValueError(f"np_bounds[{zone_key!r}] must be a dict")
            np_bounds_map[zone_key] = val

    zones: list[_ZoneSpec] = []
    zone_index: dict[str, int] = {}

    for idx, item in enumerate(raw_zones):
        if isinstance(item, str):
            zone_id = _require_non_empty_str(item, f"zones[{idx}]")
            bound_override = np_bounds_map.get(zone_id, {})
            np_min = _optional_finite_float(
                bound_override.get("np_min_mw"), f"np_bounds[{zone_id!r}].np_min_mw"
            )
            np_max = _optional_finite_float(
                bound_override.get("np_max_mw"), f"np_bounds[{zone_id!r}].np_max_mw"
            )
        elif isinstance(item, dict):
            zone_id = _require_non_empty_str(
                item.get("zone_id"), f"zones[{idx}].zone_id"
            )
            bound_override = np_bounds_map.get(zone_id, {})
            raw_min = (
                bound_override["np_min_mw"]
                if "np_min_mw" in bound_override
                else item.get("np_min_mw")
            )
            raw_max = (
                bound_override["np_max_mw"]
                if "np_max_mw" in bound_override
                else item.get("np_max_mw")
            )
            np_min = _optional_finite_float(raw_min, f"zones[{zone_id!r}].np_min_mw")
            np_max = _optional_finite_float(raw_max, f"zones[{zone_id!r}].np_max_mw")
        else:
            raise ValueError(f"zones[{idx}] must be a zone_id string or dict")

        if zone_id in zone_index:
            raise ValueError(f"Duplicate zone_id: {zone_id!r}")
        if np_min is not None and np_max is not None and np_min > np_max:
            raise ValueError(
                f"Zone {zone_id!r} has np_min_mw ({np_min}) > np_max_mw ({np_max})"
            )

        zone_index[zone_id] = len(zones)
        zones.append(_ZoneSpec(zone_id=zone_id, np_min_mw=np_min, np_max_mw=np_max))

    for bound_zone in np_bounds_map:
        if bound_zone not in zone_index:
            raise ValueError(f"np_bounds references unknown zone_id: {bound_zone!r}")

    return tuple(zones), zone_index


def _validate_cnecs(
    raw_cnecs: Any,
    zones: tuple[_ZoneSpec, ...],
    zone_index: dict[str, int],
    *,
    minram_fraction: float,
    enforce_minram: bool,
) -> tuple[_CnecSpec, ...]:
    if raw_cnecs is None:
        return ()
    if not isinstance(raw_cnecs, list):
        raise ValueError("cnecs must be a list")

    seen_ids: set[str] = set()
    specs: list[_CnecSpec] = []
    num_zones = len(zones)

    for idx, entry in enumerate(raw_cnecs):
        if not isinstance(entry, dict):
            raise ValueError(f"cnecs[{idx}] must be a dict")
        cnec_id = _require_non_empty_str(entry.get("cnec_id"), f"cnecs[{idx}].cnec_id")
        if cnec_id in seen_ids:
            raise ValueError(f"Duplicate cnec_id: {cnec_id!r}")
        seen_ids.add(cnec_id)

        raw_ptdf = entry.get("ptdf")
        if not isinstance(raw_ptdf, dict):
            raise ValueError(f"CNEC {cnec_id!r} ptdf must be a dict")
        ptdf_vec = [0.0] * num_zones
        for z_key, p_val in raw_ptdf.items():
            if not isinstance(z_key, str) or z_key not in zone_index:
                raise ValueError(
                    f"CNEC {cnec_id!r} ptdf references unknown zone: {z_key!r}"
                )
            ptdf_vec[zone_index[z_key]] = _require_finite_float(
                p_val, f"CNEC {cnec_id!r} ptdf[{z_key!r}]"
            )

        presolved_raw = entry.get("presolved", True)
        if not isinstance(presolved_raw, bool):
            raise ValueError(f"CNEC {cnec_id!r} presolved must be a bool")

        f_max_opt = _optional_finite_float(
            entry.get("f_max_mw"), f"CNEC {cnec_id!r}.f_max_mw"
        )
        f_ref = _require_finite_float(
            entry.get("f_ref_mw", 0.0), f"CNEC {cnec_id!r}.f_ref_mw"
        )
        frm = _require_finite_float(
            entry.get("frm_mw", 0.0), f"CNEC {cnec_id!r}.frm_mw"
        )
        if frm < 0.0:
            raise ValueError(f"CNEC {cnec_id!r} frm_mw must be >= 0, got {frm}")
        fav = _require_finite_float(
            entry.get("fav_mw", 0.0), f"CNEC {cnec_id!r}.fav_mw"
        )
        explicit_ram = _optional_finite_float(
            entry.get("ram_mw"), f"CNEC {cnec_id!r}.ram_mw"
        )

        if f_max_opt is not None:
            if f_max_opt <= 0.0:
                raise ValueError(
                    f"CNEC {cnec_id!r} f_max_mw must be > 0, got {f_max_opt}"
                )
            computed_ram = math.fsum([f_max_opt, -f_ref, -frm, fav])
            if explicit_ram is not None:
                if abs(explicit_ram - computed_ram) > _RAM_CONSISTENCY_TOL:
                    raise ValueError(
                        f"CNEC {cnec_id!r} ram_mw ({explicit_ram}) does not match "
                        f"F_max - F_ref - FRM + FAV ({computed_ram})"
                    )
                raw_ram = explicit_ram
            else:
                raw_ram = computed_ram
            minram_floor = minram_fraction * f_max_opt
            minram_ratio: float | None = raw_ram / f_max_opt
            minram_compliant: bool | None = (
                raw_ram + _MINRAM_COMPLIANCE_TOL >= minram_floor
            )
            minram_uplift: float | None = max(0.0, minram_floor - raw_ram)
            effective_ram = max(raw_ram, minram_floor) if enforce_minram else raw_ram
        else:
            if explicit_ram is None:
                raise ValueError(
                    f"CNEC {cnec_id!r} must provide f_max_mw or explicit ram_mw"
                )
            raw_ram = explicit_ram
            minram_floor = None
            minram_ratio = None
            minram_compliant = None
            minram_uplift = None
            effective_ram = raw_ram

        specs.append(
            _CnecSpec(
                cnec_id=cnec_id,
                ptdf=tuple(ptdf_vec),
                f_max_mw=f_max_opt,
                f_ref_mw=f_ref,
                frm_mw=frm,
                fav_mw=fav,
                raw_ram_mw=raw_ram,
                ram_mw=effective_ram,
                presolved=presolved_raw,
                minram_floor_mw=minram_floor,
                minram_ratio=minram_ratio,
                minram_compliant=minram_compliant,
                minram_uplift_mw=minram_uplift,
            )
        )

    return tuple(specs)


def _validate_bids(
    raw_zonal_bids: Any,
    zones: tuple[_ZoneSpec, ...],
    zone_index: dict[str, int],
    *,
    price_floor: float,
    price_cap: float,
) -> tuple[tuple[tuple[_BidSpec, ...], ...], tuple[tuple[_BidSpec, ...], ...]]:
    if not isinstance(raw_zonal_bids, dict):
        raise ValueError("zonal_bids must be a dict mapping zone_id to supply/demand")

    for z_key in raw_zonal_bids:
        if not isinstance(z_key, str) or z_key not in zone_index:
            raise ValueError(f"zonal_bids references unknown zone_id: {z_key!r}")

    supply_by_zone: list[tuple[_BidSpec, ...]] = []
    demand_by_zone: list[tuple[_BidSpec, ...]] = []

    for z_idx, z_spec in enumerate(zones):
        z_entry = raw_zonal_bids.get(z_spec.zone_id, {})
        if not isinstance(z_entry, dict):
            raise ValueError(f"zonal_bids[{z_spec.zone_id!r}] must be a dict")

        raw_supply = z_entry.get("supply", [])
        raw_demand = z_entry.get("demand", [])
        if not isinstance(raw_supply, list):
            raise ValueError(f"zonal_bids[{z_spec.zone_id!r}].supply must be a list")
        if not isinstance(raw_demand, list):
            raise ValueError(f"zonal_bids[{z_spec.zone_id!r}].demand must be a list")

        z_supply: list[_BidSpec] = []
        for b_idx, bid in enumerate(raw_supply):
            if not isinstance(bid, dict):
                raise ValueError(
                    f"zonal_bids[{z_spec.zone_id!r}].supply[{b_idx}] must be a dict"
                )
            price = _require_finite_float(
                bid.get("price_eur_mwh"),
                f"zonal_bids[{z_spec.zone_id!r}].supply[{b_idx}].price_eur_mwh",
            )
            if price < price_floor or price > price_cap:
                raise ValueError(
                    f"Supply bid price {price} EUR/MWh in zone {z_spec.zone_id!r} "
                    f"outside allowed range [{price_floor}, {price_cap}]"
                )
            qty = _require_finite_float(
                bid.get("quantity_mw"),
                f"zonal_bids[{z_spec.zone_id!r}].supply[{b_idx}].quantity_mw",
            )
            if qty < 0.0:
                raise ValueError(
                    f"Supply bid quantity must be >= 0 in zone {z_spec.zone_id!r}, "
                    f"got {qty}"
                )
            raw_bid_id = bid.get("bid_id")
            bid_id = (
                _require_non_empty_str(
                    raw_bid_id, f"zonal_bids[{z_spec.zone_id!r}].supply[{b_idx}].bid_id"
                )
                if raw_bid_id is not None
                else f"{z_spec.zone_id}_S{b_idx}"
            )
            z_supply.append(
                _BidSpec(
                    bid_id=bid_id,
                    zone_idx=z_idx,
                    price_eur_mwh=price,
                    quantity_mw=qty,
                )
            )

        z_demand: list[_BidSpec] = []
        for b_idx, bid in enumerate(raw_demand):
            if not isinstance(bid, dict):
                raise ValueError(
                    f"zonal_bids[{z_spec.zone_id!r}].demand[{b_idx}] must be a dict"
                )
            price = _require_finite_float(
                bid.get("price_eur_mwh"),
                f"zonal_bids[{z_spec.zone_id!r}].demand[{b_idx}].price_eur_mwh",
            )
            if price < price_floor or price > price_cap:
                raise ValueError(
                    f"Demand bid price {price} EUR/MWh in zone {z_spec.zone_id!r} "
                    f"outside allowed range [{price_floor}, {price_cap}]"
                )
            qty = _require_finite_float(
                bid.get("quantity_mw"),
                f"zonal_bids[{z_spec.zone_id!r}].demand[{b_idx}].quantity_mw",
            )
            if qty < 0.0:
                raise ValueError(
                    f"Demand bid quantity must be >= 0 in zone {z_spec.zone_id!r}, "
                    f"got {qty}"
                )
            raw_bid_id = bid.get("bid_id")
            bid_id = (
                _require_non_empty_str(
                    raw_bid_id, f"zonal_bids[{z_spec.zone_id!r}].demand[{b_idx}].bid_id"
                )
                if raw_bid_id is not None
                else f"{z_spec.zone_id}_D{b_idx}"
            )
            z_demand.append(
                _BidSpec(
                    bid_id=bid_id,
                    zone_idx=z_idx,
                    price_eur_mwh=price,
                    quantity_mw=qty,
                )
            )

        supply_by_zone.append(tuple(z_supply))
        demand_by_zone.append(tuple(z_demand))

    return tuple(supply_by_zone), tuple(demand_by_zone)


def _validate_market_input(
    market_input: dict[str, Any],
    *,
    require_bids: bool = True,
) -> _ValidatedMarket:
    if not isinstance(market_input, dict):
        raise ValueError("market_input must be a dict")

    mtu_hours = _require_finite_float(
        market_input.get("mtu_hours", _DEFAULT_MTU_HOURS), "mtu_hours"
    )
    if mtu_hours <= 0.0:
        raise ValueError(f"mtu_hours must be > 0, got {mtu_hours}")

    price_floor = _require_finite_float(
        market_input.get("price_floor_eur_mwh", _DEFAULT_PRICE_FLOOR_EUR_MWH),
        "price_floor_eur_mwh",
    )
    price_cap = _require_finite_float(
        market_input.get("price_cap_eur_mwh", _DEFAULT_PRICE_CAP_EUR_MWH),
        "price_cap_eur_mwh",
    )
    if price_floor > price_cap:
        raise ValueError(
            f"price_floor_eur_mwh ({price_floor}) must be <= price_cap_eur_mwh ({price_cap})"
        )

    minram_fraction = _require_finite_float(
        market_input.get("minram_fraction", _DEFAULT_MINRAM_FRACTION),
        "minram_fraction",
    )
    if minram_fraction < 0.0 or minram_fraction > 1.0:
        raise ValueError(
            f"minram_fraction must be in [0.0, 1.0], got {minram_fraction}"
        )

    enforce_minram_raw = market_input.get("enforce_minram", False)
    if not isinstance(enforce_minram_raw, bool):
        raise ValueError("enforce_minram must be a bool")

    zones, zone_index = _validate_zones(
        market_input.get("zones"), market_input.get("np_bounds")
    )
    cnecs = _validate_cnecs(
        market_input.get("cnecs"),
        zones,
        zone_index,
        minram_fraction=minram_fraction,
        enforce_minram=enforce_minram_raw,
    )

    if require_bids or "zonal_bids" in market_input:
        supply_by_zone, demand_by_zone = _validate_bids(
            market_input.get("zonal_bids", {} if not require_bids else None),
            zones,
            zone_index,
            price_floor=price_floor,
            price_cap=price_cap,
        )
    else:
        supply_by_zone = tuple(() for _ in zones)
        demand_by_zone = tuple(() for _ in zones)

    return _ValidatedMarket(
        zones=zones,
        zone_index=zone_index,
        cnecs=cnecs,
        supply_by_zone=supply_by_zone,
        demand_by_zone=demand_by_zone,
        mtu_hours=mtu_hours,
        price_floor_eur_mwh=price_floor,
        price_cap_eur_mwh=price_cap,
        minram_fraction=minram_fraction,
        enforce_minram=enforce_minram_raw,
    )


def _build_minram_summary(
    cnecs: tuple[_CnecSpec, ...],
    minram_fraction: float,
) -> dict[str, Any]:
    checked_count = 0
    compliant_count = 0
    non_compliant_ids: list[str] = []
    uplift_terms: list[float] = []
    ratio_terms: list[float] = []
    min_ratio: float | None = None
    per_cnec: dict[str, dict[str, Any]] = {}

    for cnec in cnecs:
        if cnec.f_max_mw is not None and cnec.minram_ratio is not None:
            checked_count += 1
            ratio_terms.append(cnec.minram_ratio)
            if min_ratio is None or cnec.minram_ratio < min_ratio:
                min_ratio = cnec.minram_ratio
            if cnec.minram_compliant:
                compliant_count += 1
            else:
                non_compliant_ids.append(cnec.cnec_id)
            if cnec.minram_uplift_mw is not None:
                uplift_terms.append(cnec.minram_uplift_mw)

        per_cnec[cnec.cnec_id] = {
            "cnec_id": cnec.cnec_id,
            "presolved": cnec.presolved,
            "f_max_mw": cnec.f_max_mw,
            "f_ref_mw": cnec.f_ref_mw,
            "frm_mw": cnec.frm_mw,
            "fav_mw": cnec.fav_mw,
            "raw_ram_mw": cnec.raw_ram_mw,
            "ram_with_minram_mw": (
                max(cnec.raw_ram_mw, cnec.minram_floor_mw)
                if cnec.minram_floor_mw is not None
                else cnec.raw_ram_mw
            ),
            "minram_floor_mw": cnec.minram_floor_mw,
            "minram_ratio": cnec.minram_ratio,
            "minram_compliant": cnec.minram_compliant,
            "minram_uplift_mw": cnec.minram_uplift_mw,
        }

    non_compliant_count = checked_count - compliant_count
    compliance_rate_pct = (
        (100.0 * compliant_count / checked_count) if checked_count > 0 else 100.0
    )
    avg_ratio = math.fsum(ratio_terms) / checked_count if checked_count > 0 else None

    return {
        "minram_fraction": minram_fraction,
        "total_cnecs": len(cnecs),
        "checked_cnecs": checked_count,
        "compliant_cnecs": compliant_count,
        "non_compliant_cnecs": non_compliant_count,
        "non_compliant_cnec_ids": non_compliant_ids,
        "all_compliant": non_compliant_count == 0,
        "compliance_rate_pct": compliance_rate_pct,
        "min_ram_ratio": min_ratio,
        "average_ram_ratio": avg_ratio,
        "total_minram_uplift_mw": math.fsum(uplift_terms),
        "cnecs": per_cnec,
    }


# ---------------------------------------------------------------------------
# Pure-stdlib Bounded-Variable Revised Simplex LP Solver
# ---------------------------------------------------------------------------
def _invert_matrix(matrix: list[list[float]]) -> list[list[float]]:
    """Invert an m x m dense matrix via Gauss-Jordan with partial pivoting."""
    m = len(matrix)
    aug: list[list[float]] = [
        matrix[i][:] + [1.0 if i == j else 0.0 for j in range(m)] for i in range(m)
    ]

    for col in range(m):
        pivot_row = col
        pivot_abs = abs(aug[col][col])
        for r in range(col + 1, m):
            cand = abs(aug[r][col])
            if cand > pivot_abs:
                pivot_abs = cand
                pivot_row = r
        if pivot_abs < 1e-13:
            raise _SingularBasisError(f"Singular basis matrix at column {col}")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        pivot_val = aug[col][col]
        inv_pivot = 1.0 / pivot_val
        p_row = aug[col]
        for k in range(col, 2 * m):
            p_row[k] *= inv_pivot

        for r in range(m):
            if r == col:
                continue
            factor = aug[r][col]
            if factor == 0.0:
                continue
            target = aug[r]
            for k in range(col, 2 * m):
                target[k] -= factor * p_row[k]

    return [row[m:] for row in aug]


def _refactorize_basis(
    m: int,
    basis: list[int],
    col_nz: list[list[tuple[int, float]]],
) -> list[list[float]]:
    """Rebuild B^{-1} directly from the current basis columns."""
    b_mat: list[list[float]] = [[0.0] * m for _ in range(m)]
    for col_pos, var_idx in enumerate(basis):
        for row_idx, coeff in col_nz[var_idx]:
            b_mat[row_idx][col_pos] = coeff
    return _invert_matrix(b_mat)


def _recompute_basic_values(
    m: int,
    b_inv: list[list[float]],
    rhs: list[float],
    col_nz: list[list[tuple[int, float]]],
    status: list[int],
    upper: list[float],
) -> list[float]:
    """Compute x_B = B^{-1} * (rhs - A_N * x_N) using math.fsum."""
    eff_rhs = rhs[:]
    for j, st in enumerate(status):
        if st == _STATUS_UPPER:
            u_val = upper[j]
            for row_idx, coeff in col_nz[j]:
                eff_rhs[row_idx] = math.fsum([eff_rhs[row_idx], -coeff * u_val])

    x_b: list[float] = [0.0] * m
    for r in range(m):
        row_inv = b_inv[r]
        x_b[r] = math.fsum(row_inv[i] * eff_rhs[i] for i in range(m))
    return x_b


def _polish_unshifted_primal_and_duals(
    m: int,
    active_orig_rows: list[int],
    basis: list[int],
    costs: list[float],
    rhs_orig: list[float],
    col_nz_orig: list[list[tuple[int, float]]],
    row_sign: list[float],
    status: list[int],
    lower: list[float],
    upper_orig: list[float],
    b_inv: list[list[float]],
) -> tuple[list[float], list[float]]:
    """Run two-step iterative refinement directly on the unshifted LP system.

    Solves ``B_active x_B = rhs_active - A_N x_N`` and ``B_active^T y = c_B``
    using single-call ``math.fsum`` residuals to eliminate shift/unshift
    cancellation error.
    """
    row_remap = {orig_i: new_i for new_i, orig_i in enumerate(active_orig_rows)}
    eff_rhs_terms: list[list[float]] = [
        [row_sign[orig_i] * rhs_orig[orig_i]] for orig_i in active_orig_rows
    ]
    for j, st in enumerate(status):
        if st == _STATUS_BASIC:
            continue
        x_val = upper_orig[j] if st == _STATUS_UPPER else lower[j]
        if x_val != 0.0:
            for orig_r, coeff in col_nz_orig[j]:
                new_r = row_remap.get(orig_r)
                if new_r is not None:
                    eff_rhs_terms[new_r].append(-row_sign[orig_r] * coeff * x_val)

    eff_rhs = [math.fsum(terms) for terms in eff_rhs_terms]

    b_rows: list[list[tuple[int, float]]] = [[] for _ in range(m)]
    b_cols: list[list[tuple[int, float]]] = [[] for _ in range(m)]
    for col_pos, var_idx in enumerate(basis):
        col_entries: list[tuple[int, float]] = []
        for orig_r, coeff in col_nz_orig[var_idx]:
            new_r = row_remap.get(orig_r)
            if new_r is not None:
                signed_c = row_sign[orig_r] * coeff
                col_entries.append((new_r, signed_c))
                b_rows[new_r].append((col_pos, signed_c))
        b_cols[col_pos] = col_entries

    x_b: list[float] = [
        math.fsum(b_inv[r][i] * eff_rhs[i] for i in range(m)) for r in range(m)
    ]
    for _ in range(3):
        res_p = [
            math.fsum(eff_rhs_terms[i] + [-coeff * x_b[k] for k, coeff in b_rows[i]])
            for i in range(m)
        ]
        for r in range(m):
            dx_r = math.fsum(b_inv[r][i] * res_p[i] for i in range(m))
            x_b[r] = math.fsum([x_b[r], dx_r])

    c_b = [costs[var_idx] for var_idx in basis]
    duals: list[float] = [
        math.fsum(c_b[k] * b_inv[k][i] for k in range(m)) for i in range(m)
    ]
    for _ in range(3):
        res_d = [
            math.fsum([c_b[k]] + [-coeff * duals[i] for i, coeff in b_cols[k]])
            for k in range(m)
        ]
        for i in range(m):
            dy_i = math.fsum(res_d[k] * b_inv[k][i] for k in range(m))
            duals[i] = math.fsum([duals[i], dy_i])

    return x_b, duals


def _pivot_b_inv(
    b_inv: list[list[float]],
    d: list[float],
    leave_row: int,
) -> None:
    """Update B^{-1} in place for replacing column leave_row with column d."""
    m = len(b_inv)
    piv = d[leave_row]
    if abs(piv) < 1e-13:
        raise _SingularBasisError("Zero pivot during B_inv update")
    inv_piv = 1.0 / piv
    piv_row = b_inv[leave_row]
    for k in range(m):
        piv_row[k] *= inv_piv
    for r in range(m):
        if r == leave_row:
            continue
        factor = d[r]
        if factor == 0.0:
            continue
        target = b_inv[r]
        for k in range(m):
            target[k] -= factor * piv_row[k]


def _run_simplex_phase(
    m: int,
    n_vars: int,
    costs: list[float],
    rhs: list[float],
    col_nz: list[list[tuple[int, float]]],
    upper: list[float],
    basis: list[int],
    status: list[int],
    x_vals: list[float],
    b_inv: list[list[float]],
) -> tuple[int, list[float], list[float], list[list[float]], bool, bool]:
    """Execute bounded-variable Revised Simplex with Bland's anti-cycling rule.

    Returns ``(iterations, duals, reduced_costs, b_inv, used_bland_rule,
    converged)``; ``converged`` is False when the iteration cap was hit before
    the optimality test passed.
    """
    max_abs_c = max((abs(c) for c in costs), default=1.0)
    opt_tol = 1e-11 * max(1.0, max_abs_c)

    iterations = 0
    iters_since_refactor = 0
    degenerate_streak = 0
    used_bland_rule = False
    rechecked_after_refactor = False
    converged = False
    max_iterations = max(
        _SIMPLEX_ITERATION_CAP_FLOOR,
        _SIMPLEX_ITERATIONS_PER_DIMENSION * (n_vars + m),
    )

    duals: list[float] = [0.0] * m
    reduced_costs: list[float] = [0.0] * n_vars

    while iterations < max_iterations:
        # 1. Compute duals y^T = c_B^T B^{-1}
        for i in range(m):
            duals[i] = math.fsum(costs[basis[k]] * b_inv[k][i] for k in range(m))

        # 2. Pricing: pick entering variable (Dantzig normally, Bland on degeneracy)
        in_bland_mode = degenerate_streak >= _BLAND_DEGENERATE_THRESHOLD
        if in_bland_mode:
            used_bland_rule = True

        enter_var = -1
        best_violation = opt_tol

        for j in range(n_vars):
            st = status[j]
            if st == _STATUS_BASIC or st == _STATUS_FIXED:
                reduced_costs[j] = (
                    0.0
                    if st == _STATUS_BASIC
                    else (costs[j] - math.fsum(duals[r] * v for r, v in col_nz[j]))
                )
                continue
            rc = costs[j] - math.fsum(duals[r] * v for r, v in col_nz[j])
            reduced_costs[j] = rc

            violation = -rc if st == _STATUS_LOWER else rc
            if violation > opt_tol:
                if in_bland_mode:
                    enter_var = j
                    break
                if violation > best_violation:
                    best_violation = violation
                    enter_var = j

        if enter_var == -1:
            if not rechecked_after_refactor and iters_since_refactor > 0:
                b_inv = _refactorize_basis(m, basis, col_nz)
                x_b_fresh = _recompute_basic_values(
                    m, b_inv, rhs, col_nz, status, upper
                )
                for r, var_idx in enumerate(basis):
                    val = x_b_fresh[r]
                    u_v = upper[var_idx]
                    if val < 0.0 and val > -1e-9:
                        val = 0.0
                    elif math.isfinite(u_v) and val > u_v and val < u_v + 1e-9:
                        val = u_v
                    x_vals[var_idx] = val
                iters_since_refactor = 0
                rechecked_after_refactor = True
                continue
            converged = True
            break

        rechecked_after_refactor = False
        iterations += 1

        # 3. Compute direction d = B^{-1} A_{:, enter_var}
        enter_col = col_nz[enter_var]
        d: list[float] = [
            math.fsum(b_inv[r][row_i] * coeff for row_i, coeff in enter_col)
            for r in range(m)
        ]

        sign = 1.0 if status[enter_var] == _STATUS_LOWER else -1.0

        # 4. Ratio test
        theta_min = upper[enter_var]  # may be +inf (bound flip if finite & tightest)
        leave_row = -1
        leave_status = _STATUS_LOWER
        best_pivot_mag = 0.0
        best_leave_var_idx = n_vars + 1

        for r in range(m):
            v_r = sign * d[r]
            if abs(v_r) <= _PIVOT_TOL:
                continue
            b_var = basis[r]
            x_r = x_vals[b_var]
            if v_r > _PIVOT_TOL:
                ratio = max(0.0, x_r) / v_r
                cand_leave_status = _STATUS_LOWER
            else:
                u_r = upper[b_var]
                if not math.isfinite(u_r):
                    continue
                ratio = max(0.0, u_r - x_r) / (-v_r)
                cand_leave_status = _STATUS_UPPER

            if ratio < theta_min - 1e-12:
                theta_min = ratio
                leave_row = r
                leave_status = cand_leave_status
                best_pivot_mag = abs(v_r)
                best_leave_var_idx = b_var
            elif abs(ratio - theta_min) <= 1e-12:
                if in_bland_mode:
                    if leave_row == -1:
                        if b_var < enter_var:
                            theta_min = min(theta_min, ratio)
                            leave_row = r
                            leave_status = cand_leave_status
                            best_leave_var_idx = b_var
                    elif b_var < best_leave_var_idx:
                        theta_min = min(theta_min, ratio)
                        leave_row = r
                        leave_status = cand_leave_status
                        best_leave_var_idx = b_var
                else:
                    if leave_row != -1 and abs(v_r) > best_pivot_mag:
                        theta_min = min(theta_min, ratio)
                        leave_row = r
                        leave_status = cand_leave_status
                        best_pivot_mag = abs(v_r)
                        best_leave_var_idx = b_var

        if not math.isfinite(theta_min):
            raise RuntimeError("Unbounded LP encountered during FBMC simplex solve")

        if theta_min <= 1e-12:
            degenerate_streak += 1
        else:
            degenerate_streak = 0

        # 5. Update primal values
        for r in range(m):
            b_var = basis[r]
            new_val = x_vals[b_var] - theta_min * (sign * d[r])
            u_b = upper[b_var]
            if new_val < 0.0 and new_val > -1e-9:
                new_val = 0.0
            elif math.isfinite(u_b) and new_val > u_b and new_val < u_b + 1e-9:
                new_val = u_b
            x_vals[b_var] = new_val

        if leave_row == -1:
            # Entering variable flipped from LOWER to UPPER (or vice versa)
            if status[enter_var] == _STATUS_LOWER:
                status[enter_var] = _STATUS_UPPER
                x_vals[enter_var] = upper[enter_var]
            else:
                status[enter_var] = _STATUS_LOWER
                x_vals[enter_var] = 0.0
        else:
            # Standard basis exchange
            if status[enter_var] == _STATUS_LOWER:
                x_vals[enter_var] = theta_min
            else:
                x_vals[enter_var] = upper[enter_var] - theta_min

            leave_var = basis[leave_row]
            status[leave_var] = leave_status
            x_vals[leave_var] = (
                0.0 if leave_status == _STATUS_LOWER else upper[leave_var]
            )

            status[enter_var] = _STATUS_BASIC
            basis[leave_row] = enter_var

            iters_since_refactor += 1
            need_refactor = (
                iters_since_refactor >= _REFACTOR_INTERVAL or abs(d[leave_row]) < 1e-8
            )
            if need_refactor:
                b_inv = _refactorize_basis(m, basis, col_nz)
                x_b_fresh = _recompute_basic_values(
                    m, b_inv, rhs, col_nz, status, upper
                )
                for r, var_idx in enumerate(basis):
                    val = x_b_fresh[r]
                    u_v = upper[var_idx]
                    if val < 0.0 and val > -1e-9:
                        val = 0.0
                    elif math.isfinite(u_v) and val > u_v and val < u_v + 1e-9:
                        val = u_v
                    x_vals[var_idx] = val
                iters_since_refactor = 0
            else:
                try:
                    _pivot_b_inv(b_inv, d, leave_row)
                except _SingularBasisError:
                    b_inv = _refactorize_basis(m, basis, col_nz)
                    iters_since_refactor = 0

    # Final exact dual & reduced-cost computation
    for i in range(m):
        duals[i] = math.fsum(costs[basis[k]] * b_inv[k][i] for k in range(m))
    for j in range(n_vars):
        if status[j] == _STATUS_BASIC:
            reduced_costs[j] = 0.0
        else:
            reduced_costs[j] = costs[j] - math.fsum(duals[r] * v for r, v in col_nz[j])

    return iterations, duals, reduced_costs, b_inv, used_bland_rule, converged


def _solve_bounded_lp(
    m_orig: int,
    costs: list[float],
    col_nz_orig: list[list[tuple[int, float]]],
    rhs_orig: list[float],
    lower: list[float],
    upper_orig: list[float],
    initial_slack_rows: dict[int, int],
) -> _LPSolution:
    """Solve min c^T x s.t. A x = b, l <= x <= u via Phase-I/Phase-II Simplex.

    ``initial_slack_rows`` maps ``row_idx -> var_idx`` for unbounded-above
    non-negative slack variables whose column is ``+e_{row_idx}`` (and whose
    lower bound is ``0.0``).
    """
    n_orig = len(costs)

    # Shift variables: x_tilde = x - lower, so 0 <= x_tilde <= u_tilde
    u_tilde: list[float] = [
        (upper_orig[j] - lower[j]) if math.isfinite(upper_orig[j]) else math.inf
        for j in range(n_orig)
    ]
    for j, u_val in enumerate(u_tilde):
        if u_val < 0.0:
            return _LPSolution(
                status="infeasible",
                primal=(),
                duals=(),
                reduced_costs=(),
                objective=0.0,
                phase1_iterations=0,
                phase2_iterations=0,
                primal_residual=-u_val,
                dual_residual=0.0,
                used_bland_rule=False,
                infeasible_reason=(
                    f"Inverted variable bounds on column {j}: "
                    f"lower ({lower[j]:.6g}) > upper ({upper_orig[j]:.6g})"
                ),
            )

    # Compute shifted RHS: b_tilde = b - A * lower
    rhs_shift = rhs_orig[:]
    for j in range(n_orig):
        lj = lower[j]
        if lj != 0.0:
            for row_i, coeff in col_nz_orig[j]:
                rhs_shift[row_i] = math.fsum([rhs_shift[row_i], -coeff * lj])

    # Ensure every shifted RHS >= 0 by flipping row signs where needed
    row_sign: list[float] = [1.0] * m_orig
    for i in range(m_orig):
        if rhs_shift[i] < 0.0:
            row_sign[i] = -1.0
            rhs_shift[i] = -rhs_shift[i]

    col_nz: list[list[tuple[int, float]]] = [
        [(r, coeff * row_sign[r]) for r, coeff in col_nz_orig[j]] for j in range(n_orig)
    ]

    # Build Phase-I basis: reuse +1 slacks when row was not negated
    basis: list[int] = [-1] * m_orig
    status: list[int] = [
        _STATUS_FIXED if u_tilde[j] == 0.0 else _STATUS_LOWER for j in range(n_orig)
    ]
    x_vals: list[float] = [0.0] * n_orig

    art_indices: list[int] = []
    art_row_map: dict[int, int] = {}
    phase1_col_nz: list[list[tuple[int, float]]] = [c[:] for c in col_nz]
    phase1_upper: list[float] = u_tilde[:]

    for i in range(m_orig):
        slack_var = initial_slack_rows.get(i)
        if (
            slack_var is not None
            and row_sign[i] > 0.0
            and status[slack_var] != _STATUS_FIXED
        ):
            basis[i] = slack_var
            status[slack_var] = _STATUS_BASIC
            x_vals[slack_var] = rhs_shift[i]
        else:
            art_var = len(phase1_col_nz)
            art_indices.append(art_var)
            art_row_map[art_var] = i
            phase1_col_nz.append([(i, 1.0)])
            phase1_upper.append(math.inf)
            status.append(_STATUS_BASIC)
            x_vals.append(rhs_shift[i])
            basis[i] = art_var

    n_phase1 = len(phase1_col_nz)
    phase1_costs: list[float] = [0.0] * n_orig + [1.0] * len(art_indices)
    b_inv: list[list[float]] = [
        [1.0 if r == c else 0.0 for c in range(m_orig)] for r in range(m_orig)
    ]

    phase1_iters = 0
    used_bland = False
    if art_indices:
        phase1_iters, _, _, b_inv, bland1, converged1 = _run_simplex_phase(
            m_orig,
            n_phase1,
            phase1_costs,
            rhs_shift,
            phase1_col_nz,
            phase1_upper,
            basis,
            status,
            x_vals,
            b_inv,
        )
        used_bland = used_bland or bland1

        phase1_obj = math.fsum(abs(x_vals[a]) for a in art_indices)
        max_rhs = max((abs(v) for v in rhs_shift), default=1.0)
        phase1_tol = _PHASE1_INFEAS_TOL * max(1.0, max_rhs)
        if phase1_obj > phase1_tol or any(x_vals[a] < -phase1_tol for a in art_indices):
            return _LPSolution(
                status="infeasible" if converged1 else "iteration_limit",
                primal=(),
                duals=(),
                reduced_costs=(),
                objective=0.0,
                phase1_iterations=phase1_iters,
                phase2_iterations=0,
                primal_residual=phase1_obj,
                dual_residual=0.0,
                used_bland_rule=used_bland,
                infeasible_reason=(
                    f"Phase-I infeasibility detected (artificial sum = {phase1_obj:.6g} MW)"
                    if converged1
                    else (
                        f"Phase-I simplex hit the iteration cap ({phase1_iters}) "
                        f"with artificial sum {phase1_obj:.6g} MW"
                    )
                ),
            )

    # Drive out any artificial variables remaining in the basis at value 0
    dropped_orig_rows: set[int] = set()
    kept_basis_slots: list[int] = []
    art_set = set(art_indices)

    for slot in range(m_orig):
        b_var = basis[slot]
        if b_var not in art_set:
            kept_basis_slots.append(slot)
            continue

        # Try pivoting in a non-basic non-fixed original variable with non-zero pivot
        best_j = -1
        best_piv = _PIVOT_TOL
        for j in range(n_orig):
            if status[j] == _STATUS_BASIC or status[j] == _STATUS_FIXED:
                continue
            piv_val = math.fsum(b_inv[slot][r] * coeff for r, coeff in col_nz[j])
            if abs(piv_val) > best_piv:
                best_piv = abs(piv_val)
                best_j = j

        if best_j != -1:
            d_col = [
                math.fsum(b_inv[r][row_i] * coeff for row_i, coeff in col_nz[best_j])
                for r in range(m_orig)
            ]
            status[b_var] = _STATUS_LOWER
            x_vals[b_var] = 0.0
            status[best_j] = _STATUS_BASIC
            basis[slot] = best_j
            _pivot_b_inv(b_inv, d_col, slot)
            kept_basis_slots.append(slot)
        else:
            # Redundant equality row: drop the exact original row of this artificial variable.
            dropped_orig_rows.add(art_row_map[b_var])
            status[b_var] = _STATUS_LOWER
            x_vals[b_var] = 0.0

    # Build Phase-II reduced system (original variables only, redundant rows removed)
    active_orig_rows = [i for i in range(m_orig) if i not in dropped_orig_rows]
    row_remap = {orig_i: new_i for new_i, orig_i in enumerate(active_orig_rows)}
    m_active = len(active_orig_rows)

    phase2_basis = [basis[slot] for slot in kept_basis_slots]
    phase2_status = status[:n_orig]
    phase2_x = x_vals[:n_orig]
    phase2_rhs = [rhs_shift[i] for i in active_orig_rows]
    phase2_col_nz: list[list[tuple[int, float]]] = [
        [(row_remap[r], coeff) for r, coeff in col_nz[j] if r in row_remap]
        for j in range(n_orig)
    ]

    if m_active == 0:
        # Degenerate all-fixed trivial problem
        duals_orig = [0.0] * m_orig
        rc_orig = costs[:]
        x_unshifted = [lower[j] + phase2_x[j] for j in range(n_orig)]
        obj = math.fsum(costs[j] * x_unshifted[j] for j in range(n_orig))
        return _LPSolution(
            status="optimal",
            primal=tuple(x_unshifted),
            duals=tuple(duals_orig),
            reduced_costs=tuple(rc_orig),
            objective=obj,
            phase1_iterations=phase1_iters,
            phase2_iterations=0,
            primal_residual=0.0,
            dual_residual=0.0,
            used_bland_rule=used_bland,
            infeasible_reason=None,
        )

    phase2_b_inv = _refactorize_basis(m_active, phase2_basis, phase2_col_nz)
    x_b_clean = _recompute_basic_values(
        m_active, phase2_b_inv, phase2_rhs, phase2_col_nz, phase2_status, u_tilde
    )
    for r, var_idx in enumerate(phase2_basis):
        val = x_b_clean[r]
        u_v = u_tilde[var_idx]
        if val < 0.0 and val > -1e-9:
            val = 0.0
        elif math.isfinite(u_v) and val > u_v and val < u_v + 1e-9:
            val = u_v
        phase2_x[var_idx] = val

    phase2_iters, duals_active, reduced_costs, phase2_b_inv, bland2, converged2 = (
        _run_simplex_phase(
            m_active,
            n_orig,
            costs,
            phase2_rhs,
            phase2_col_nz,
            u_tilde,
            phase2_basis,
            phase2_status,
            phase2_x,
            phase2_b_inv,
        )
    )
    used_bland = used_bland or bland2
    if not converged2:
        return _LPSolution(
            status="iteration_limit",
            primal=(),
            duals=(),
            reduced_costs=(),
            objective=0.0,
            phase1_iterations=phase1_iters,
            phase2_iterations=phase2_iters,
            primal_residual=0.0,
            dual_residual=0.0,
            used_bland_rule=used_bland,
            infeasible_reason=(
                f"Phase-II simplex hit the iteration cap ({phase2_iters}) "
                "before reaching optimality"
            ),
        )

    # Final exact refactorization + three-step unshifted iterative refinement
    phase2_b_inv = _refactorize_basis(m_active, phase2_basis, phase2_col_nz)
    x_b_unshifted, duals_active = _polish_unshifted_primal_and_duals(
        m_active,
        active_orig_rows,
        phase2_basis,
        costs,
        rhs_orig,
        col_nz_orig,
        row_sign,
        phase2_status,
        lower,
        upper_orig,
        phase2_b_inv,
    )

    x_unshifted = [
        upper_orig[j] if phase2_status[j] == _STATUS_UPPER else lower[j]
        for j in range(n_orig)
    ]
    for r, var_idx in enumerate(phase2_basis):
        val = x_b_unshifted[r]
        lo_v = lower[var_idx]
        hi_v = upper_orig[var_idx]
        if val < lo_v and val > lo_v - 1e-9:
            val = lo_v
        elif math.isfinite(hi_v) and val > hi_v and val < hi_v + 1e-9:
            val = hi_v
        x_unshifted[var_idx] = val

    duals_orig = [0.0] * m_orig
    for new_i, orig_i in enumerate(active_orig_rows):
        duals_orig[orig_i] = row_sign[orig_i] * duals_active[new_i]

    # Compute exact primal & dual residuals against original system
    ax_terms: list[list[float]] = [[] for _ in range(m_orig)]
    for j in range(n_orig):
        xj = x_unshifted[j]
        if xj != 0.0:
            for orig_r, coeff in col_nz_orig[j]:
                ax_terms[orig_r].append(coeff * xj)
    primal_res = 0.0
    for i in range(m_orig):
        res_i = abs(math.fsum(ax_terms[i]) - rhs_orig[i])
        if res_i > primal_res:
            primal_res = res_i

    dual_res = 0.0
    rc_exact: list[float] = [0.0] * n_orig
    for j in range(n_orig):
        rc_j = costs[j] - math.fsum(
            duals_orig[r] * coeff for r, coeff in col_nz_orig[j]
        )
        rc_exact[j] = rc_j
        st = phase2_status[j]
        if st == _STATUS_LOWER and rc_j < -dual_res:
            dual_res = -rc_j
        elif st == _STATUS_UPPER and rc_j > dual_res:
            dual_res = rc_j
        elif st == _STATUS_BASIC and abs(rc_j) > dual_res:
            dual_res = abs(rc_j)

    obj_val = math.fsum(costs[j] * x_unshifted[j] for j in range(n_orig))

    return _LPSolution(
        status="optimal",
        primal=tuple(x_unshifted),
        duals=tuple(duals_orig),
        reduced_costs=tuple(rc_exact),
        objective=obj_val,
        phase1_iterations=phase1_iters,
        phase2_iterations=phase2_iters,
        primal_residual=primal_res,
        dual_residual=dual_res,
        used_bland_rule=used_bland,
        infeasible_reason=None,
    )


# ---------------------------------------------------------------------------
# Internal isolated (1D merit-order) and coupled LP clearing helpers
# ---------------------------------------------------------------------------
def _clear_single_zone_isolated(
    supply_bids: tuple[_BidSpec, ...],
    demand_bids: tuple[_BidSpec, ...],
    *,
    mtu_hours: float,
    include_bid_dispatch: bool,
) -> dict[str, Any]:
    """Exact 1D merit-order clearing for one isolated (autarky) zone."""
    s_indexed = [
        (bid.price_eur_mwh, idx, bid)
        for idx, bid in enumerate(supply_bids)
        if bid.quantity_mw > 0.0
    ]
    d_indexed = [
        (-bid.price_eur_mwh, idx, bid)
        for idx, bid in enumerate(demand_bids)
        if bid.quantity_mw > 0.0
    ]
    s_indexed.sort(key=lambda item: (item[0], item[1]))
    d_indexed.sort(key=lambda item: (item[0], item[1]))

    s_cleared: dict[int, float] = {}
    d_cleared: dict[int, float] = {}

    s_pos = 0
    d_pos = 0
    s_rem = s_indexed[0][2].quantity_mw if s_indexed else 0.0
    d_rem = d_indexed[0][2].quantity_mw if d_indexed else 0.0

    last_s_price: float | None = None
    last_d_price: float | None = None
    cleared_terms: list[float] = []
    supply_cost_terms: list[float] = []
    demand_val_terms: list[float] = []

    while s_pos < len(s_indexed) and d_pos < len(d_indexed):
        s_price, s_orig_idx, _ = s_indexed[s_pos]
        d_neg_price, d_orig_idx, _ = d_indexed[d_pos]
        d_price = -d_neg_price

        if d_price + 1e-12 < s_price:
            break

        matched = s_rem if s_rem <= d_rem else d_rem
        if matched > 0.0:
            s_cleared[s_orig_idx] = s_cleared.get(s_orig_idx, 0.0) + matched
            d_cleared[d_orig_idx] = d_cleared.get(d_orig_idx, 0.0) + matched
            cleared_terms.append(matched)
            supply_cost_terms.append(s_price * matched * mtu_hours)
            demand_val_terms.append(d_price * matched * mtu_hours)
            last_s_price = s_price
            last_d_price = d_price

        s_rem -= matched
        d_rem -= matched

        if s_rem <= 1e-12:
            s_pos += 1
            s_rem = s_indexed[s_pos][2].quantity_mw if s_pos < len(s_indexed) else 0.0
        if d_rem <= 1e-12:
            d_pos += 1
            d_rem = d_indexed[d_pos][2].quantity_mw if d_pos < len(d_indexed) else 0.0

    next_s_price: float | None = (
        s_indexed[s_pos][0] if s_pos < len(s_indexed) and s_rem > 1e-12 else None
    )
    next_d_price: float | None = (
        -d_indexed[d_pos][0] if d_pos < len(d_indexed) and d_rem > 1e-12 else None
    )

    low_candidates = [p for p in (last_s_price, next_d_price) if p is not None]
    high_candidates = [p for p in (last_d_price, next_s_price) if p is not None]

    if low_candidates and high_candidates:
        p_low = max(low_candidates)
        p_high = min(high_candidates)
        clearing_price = 0.5 * (p_low + p_high)
    elif low_candidates:
        clearing_price = max(low_candidates)
    elif high_candidates:
        clearing_price = min(high_candidates)
    else:
        clearing_price = 0.0

    total_cleared_mw = math.fsum(cleared_terms)
    total_demand_val = math.fsum(demand_val_terms)
    total_supply_cost = math.fsum(supply_cost_terms)
    welfare_eur = math.fsum([total_demand_val, -total_supply_cost])
    producer_surplus_eur = math.fsum(
        [clearing_price * total_cleared_mw * mtu_hours, -total_supply_cost]
    )
    consumer_surplus_eur = math.fsum(
        [total_demand_val, -clearing_price * total_cleared_mw * mtu_hours]
    )

    result: dict[str, Any] = {
        "clearing_price_eur_mwh": clearing_price,
        "net_position_mw": 0.0,
        "total_supply_cleared_mw": total_cleared_mw,
        "total_demand_cleared_mw": total_cleared_mw,
        "social_welfare_eur": welfare_eur,
        "producer_surplus_eur": producer_surplus_eur,
        "consumer_surplus_eur": consumer_surplus_eur,
    }

    if include_bid_dispatch:
        result["supply_dispatch"] = [
            {
                "bid_id": bid.bid_id,
                "price_eur_mwh": bid.price_eur_mwh,
                "offered_mw": bid.quantity_mw,
                "cleared_mw": s_cleared.get(idx, 0.0),
                "acceptance_ratio": (
                    s_cleared.get(idx, 0.0) / bid.quantity_mw
                    if bid.quantity_mw > 0.0
                    else 0.0
                ),
            }
            for idx, bid in enumerate(supply_bids)
        ]
        result["demand_dispatch"] = [
            {
                "bid_id": bid.bid_id,
                "price_eur_mwh": bid.price_eur_mwh,
                "offered_mw": bid.quantity_mw,
                "cleared_mw": d_cleared.get(idx, 0.0),
                "acceptance_ratio": (
                    d_cleared.get(idx, 0.0) / bid.quantity_mw
                    if bid.quantity_mw > 0.0
                    else 0.0
                ),
            }
            for idx, bid in enumerate(demand_bids)
        ]

    return result


def _solve_fbmc_validated(
    market: _ValidatedMarket,
    *,
    include_bid_dispatch: bool,
) -> dict[str, Any]:
    """Assemble and solve the exact FBMC LP for a validated market snapshot."""
    zones = market.zones
    num_zones = len(zones)
    active_cnecs = [c for c in market.cnecs if c.presolved]
    num_active_cnecs = len(active_cnecs)
    mtu_hours = market.mtu_hours

    # Row layout:
    #   0 .. Z-1        : zonal balance (sum g_s - sum q_b - NP_z = 0)
    #   Z               : system net-position balance (sum NP_z = 0)
    #   Z+1 .. Z+C_act  : active CNEC limits (sum PTDF_{c,z} NP_z + s_c = RAM_c)
    sys_row = num_zones
    cnec_row_offset = num_zones + 1
    m_rows = num_zones + 1 + num_active_cnecs

    costs: list[float] = []
    col_nz: list[list[tuple[int, float]]] = []
    lower: list[float] = []
    upper: list[float] = []

    # Supply bid columns (positive quantity only)
    supply_var_map: dict[tuple[int, int], int] = {}
    max_supply_by_zone: list[float] = [0.0] * num_zones
    for z_idx in range(num_zones):
        z_qty_terms: list[float] = []
        for b_idx, bid in enumerate(market.supply_by_zone[z_idx]):
            if bid.quantity_mw <= 0.0:
                continue
            z_qty_terms.append(bid.quantity_mw)
            var_idx = len(costs)
            supply_var_map[(z_idx, b_idx)] = var_idx
            costs.append(bid.price_eur_mwh)
            col_nz.append([(z_idx, 1.0)])
            lower.append(0.0)
            upper.append(bid.quantity_mw)
        max_supply_by_zone[z_idx] = math.fsum(z_qty_terms)

    # Demand bid columns (positive quantity only)
    demand_var_map: dict[tuple[int, int], int] = {}
    max_demand_by_zone: list[float] = [0.0] * num_zones
    for z_idx in range(num_zones):
        z_qty_terms = []
        for b_idx, bid in enumerate(market.demand_by_zone[z_idx]):
            if bid.quantity_mw <= 0.0:
                continue
            z_qty_terms.append(bid.quantity_mw)
            var_idx = len(costs)
            demand_var_map[(z_idx, b_idx)] = var_idx
            costs.append(-bid.price_eur_mwh)
            col_nz.append([(z_idx, -1.0)])
            lower.append(0.0)
            upper.append(bid.quantity_mw)
        max_demand_by_zone[z_idx] = math.fsum(z_qty_terms)

    minram_summary = _build_minram_summary(market.cnecs, market.minram_fraction)

    def _infeasible_result(
        reason: str,
        *,
        phase1_iterations: int = 0,
        phase2_iterations: int = 0,
        primal_residual: float = 0.0,
        dual_residual: float = 0.0,
        used_bland_rule: bool = False,
        status: str = "infeasible",
    ) -> dict[str, Any]:
        return {
            "status": status,
            "infeasible_reason": reason,
            "mtu_hours": mtu_hours,
            "enforce_minram": market.enforce_minram,
            "social_welfare_eur": 0.0,
            "consumer_surplus_eur": 0.0,
            "producer_surplus_eur": 0.0,
            "congestion_rent_eur": 0.0,
            "cnec_congestion_rent_total_eur": 0.0,
            "np_bound_congestion_rent_eur": 0.0,
            "congestion_rent_identity_residual_eur": 0.0,
            "max_price_spread_identity_residual_eur_mwh": 0.0,
            "system_lambda_eur_mwh": 0.0,
            "zonal_prices_eur_mwh": {},
            "net_positions_mw": {},
            "net_position_balance_residual_mw": 0.0,
            "zonal_results": {},
            "cnec_results": {},
            "binding_cnecs": [],
            "price_converged": False,
            "max_price_spread_eur_mwh": 0.0,
            "minram_summary": minram_summary,
            "solver_diagnostics": {
                "phase1_iterations": phase1_iterations,
                "phase2_iterations": phase2_iterations,
                "primal_residual": primal_residual,
                "dual_residual": dual_residual,
                "strong_duality_gap_eur": 0.0,
                "used_bland_rule": used_bland_rule,
            },
        }

    # Net-position columns NP_z
    np_var_indices: list[int] = []
    explicit_np_min: list[float | None] = []
    explicit_np_max: list[float | None] = []
    for z_idx, z_spec in enumerate(zones):
        if (
            z_spec.np_min_mw is not None
            and z_spec.np_min_mw > max_supply_by_zone[z_idx] + _FEAS_TOL
        ):
            return _infeasible_result(
                f"Zone {z_spec.zone_id!r} np_min_mw ({z_spec.np_min_mw:.6g} MW) "
                f"exceeds maximum available supply ({max_supply_by_zone[z_idx]:.6g} MW)",
                primal_residual=z_spec.np_min_mw - max_supply_by_zone[z_idx],
            )
        if (
            z_spec.np_max_mw is not None
            and z_spec.np_max_mw < -max_demand_by_zone[z_idx] - _FEAS_TOL
        ):
            return _infeasible_result(
                f"Zone {z_spec.zone_id!r} np_max_mw ({z_spec.np_max_mw:.6g} MW) "
                f"is below minimum physically achievable net position "
                f"({-max_demand_by_zone[z_idx]:.6g} MW)",
                primal_residual=-max_demand_by_zone[z_idx] - z_spec.np_max_mw,
            )

        var_idx = len(costs)
        np_var_indices.append(var_idx)
        costs.append(0.0)

        col_entries: list[tuple[int, float]] = [(z_idx, -1.0), (sys_row, 1.0)]
        for c_idx, cnec in enumerate(active_cnecs):
            ptdf_val = cnec.ptdf[z_idx]
            if ptdf_val != 0.0:
                col_entries.append((cnec_row_offset + c_idx, ptdf_val))
        col_nz.append(col_entries)

        margin = max(
            10.0, 0.5 * (max_supply_by_zone[z_idx] + max_demand_by_zone[z_idx])
        )
        phys_min = -max_demand_by_zone[z_idx] - margin
        phys_max = max_supply_by_zone[z_idx] + margin

        if z_spec.np_min_mw is not None and z_spec.np_min_mw >= phys_min:
            eff_min = z_spec.np_min_mw
            explicit_np_min.append(z_spec.np_min_mw)
        else:
            eff_min = phys_min
            explicit_np_min.append(None)

        if z_spec.np_max_mw is not None and z_spec.np_max_mw <= phys_max:
            eff_max = z_spec.np_max_mw
            explicit_np_max.append(z_spec.np_max_mw)
        else:
            eff_max = phys_max
            explicit_np_max.append(None)

        lower.append(eff_min)
        upper.append(eff_max)

    # Active CNEC slack columns s_c >= 0
    slack_var_indices: list[int] = []
    initial_slack_rows: dict[int, int] = {}
    for c_idx in range(num_active_cnecs):
        row_i = cnec_row_offset + c_idx
        var_idx = len(costs)
        slack_var_indices.append(var_idx)
        initial_slack_rows[row_i] = var_idx
        costs.append(0.0)
        col_nz.append([(row_i, 1.0)])
        lower.append(0.0)
        upper.append(math.inf)

    rhs: list[float] = [0.0] * (num_zones + 1) + [cnec.ram_mw for cnec in active_cnecs]

    lp_sol = _solve_bounded_lp(
        m_rows,
        costs,
        col_nz,
        rhs,
        lower,
        upper,
        initial_slack_rows,
    )

    if lp_sol.status != "optimal":
        return _infeasible_result(
            lp_sol.infeasible_reason or "FBMC LP is infeasible",
            phase1_iterations=lp_sol.phase1_iterations,
            phase2_iterations=lp_sol.phase2_iterations,
            primal_residual=lp_sol.primal_residual,
            dual_residual=lp_sol.dual_residual,
            used_bland_rule=lp_sol.used_bland_rule,
            status=lp_sol.status,
        )

    # Recover exact zonal clearing prices, net positions, and duals
    zonal_prices_vec = [lp_sol.duals[z_idx] for z_idx in range(num_zones)]
    system_lambda = lp_sol.duals[sys_row]
    np_vec = [lp_sol.primal[var_idx] for var_idx in np_var_indices]

    # Recover NP box bound duals (nu_min >= 0, nu_max >= 0)
    nu_min_vec: list[float] = [0.0] * num_zones
    nu_max_vec: list[float] = [0.0] * num_zones
    np_bound_rent_terms: list[float] = []
    for z_idx, var_idx in enumerate(np_var_indices):
        rc_np = lp_sol.reduced_costs[var_idx]
        min_bound = explicit_np_min[z_idx]
        max_bound = explicit_np_max[z_idx]
        if rc_np > 1e-12 and min_bound is not None:
            nu_min_vec[z_idx] = rc_np
            np_bound_rent_terms.append(-rc_np * min_bound * mtu_hours)
        elif rc_np < -1e-12 and max_bound is not None:
            nu_max_vec[z_idx] = -rc_np
            np_bound_rent_terms.append((-rc_np) * max_bound * mtu_hours)

    # Active CNEC shadow prices mu_c = -dual_c >= 0
    active_mu_by_id: dict[str, float] = {}
    for c_idx, cnec in enumerate(active_cnecs):
        raw_mu = -lp_sol.duals[cnec_row_offset + c_idx]
        active_mu_by_id[cnec.cnec_id] = 0.0 if abs(raw_mu) < 1e-13 else max(0.0, raw_mu)

    # Build CNEC results (both presolved and non-presolved)
    cnec_results: dict[str, dict[str, Any]] = {}
    binding_cnecs: list[str] = []
    cnec_rent_terms: list[float] = []
    for cnec in market.cnecs:
        flow_mw = math.fsum(
            cnec.ptdf[z_idx] * np_vec[z_idx] for z_idx in range(num_zones)
        )
        slack_mw = math.fsum([cnec.ram_mw, -flow_mw])
        mu_c = active_mu_by_id.get(cnec.cnec_id, 0.0)
        is_binding = cnec.presolved and slack_mw <= _BINDING_SLACK_TOL
        is_price_setting = cnec.presolved and mu_c > _PRICE_SETTING_DUAL_TOL
        if is_binding:
            binding_cnecs.append(cnec.cnec_id)
        cnec_rent_eur = mu_c * cnec.ram_mw * mtu_hours
        if cnec.presolved:
            cnec_rent_terms.append(cnec_rent_eur)
        utilization_ratio = (flow_mw / cnec.ram_mw) if cnec.ram_mw > 0.0 else None

        cnec_results[cnec.cnec_id] = {
            "cnec_id": cnec.cnec_id,
            "presolved": cnec.presolved,
            "f_max_mw": cnec.f_max_mw,
            "raw_ram_mw": cnec.raw_ram_mw,
            "ram_mw": cnec.ram_mw,
            "flow_mw": flow_mw,
            "slack_mw": slack_mw,
            "utilization_ratio": utilization_ratio,
            "shadow_price_eur_mwh": mu_c,
            "is_binding": is_binding,
            "is_price_setting": is_price_setting,
            "congestion_rent_eur": cnec_rent_eur,
            "minram_compliant": cnec.minram_compliant,
            "minram_ratio": cnec.minram_ratio,
            "minram_uplift_mw": cnec.minram_uplift_mw,
        }

    # Build zonal results and surpluses
    zonal_results: dict[str, dict[str, Any]] = {}
    zonal_prices_out: dict[str, float] = {}
    net_positions_out: dict[str, float] = {}
    total_ps_terms: list[float] = []
    total_cs_terms: list[float] = []
    market_rent_terms: list[float] = []

    for z_idx, z_spec in enumerate(zones):
        lam_z = zonal_prices_vec[z_idx]
        np_z = np_vec[z_idx]
        zonal_prices_out[z_spec.zone_id] = lam_z
        net_positions_out[z_spec.zone_id] = np_z
        market_rent_terms.append(-lam_z * np_z * mtu_hours)

        s_mw_terms: list[float] = []
        ps_terms: list[float] = []
        s_dispatch: list[dict[str, Any]] = []
        for b_idx, bid in enumerate(market.supply_by_zone[z_idx]):
            var_opt = supply_var_map.get((z_idx, b_idx))
            cleared = lp_sol.primal[var_opt] if var_opt is not None else 0.0
            s_mw_terms.append(cleared)
            ps_terms.append((lam_z - bid.price_eur_mwh) * cleared * mtu_hours)
            if include_bid_dispatch:
                s_dispatch.append(
                    {
                        "bid_id": bid.bid_id,
                        "price_eur_mwh": bid.price_eur_mwh,
                        "offered_mw": bid.quantity_mw,
                        "cleared_mw": cleared,
                        "acceptance_ratio": (
                            cleared / bid.quantity_mw if bid.quantity_mw > 0.0 else 0.0
                        ),
                    }
                )

        d_mw_terms: list[float] = []
        cs_terms: list[float] = []
        d_dispatch: list[dict[str, Any]] = []
        for b_idx, bid in enumerate(market.demand_by_zone[z_idx]):
            var_opt = demand_var_map.get((z_idx, b_idx))
            cleared = lp_sol.primal[var_opt] if var_opt is not None else 0.0
            d_mw_terms.append(cleared)
            cs_terms.append((bid.price_eur_mwh - lam_z) * cleared * mtu_hours)
            if include_bid_dispatch:
                d_dispatch.append(
                    {
                        "bid_id": bid.bid_id,
                        "price_eur_mwh": bid.price_eur_mwh,
                        "offered_mw": bid.quantity_mw,
                        "cleared_mw": cleared,
                        "acceptance_ratio": (
                            cleared / bid.quantity_mw if bid.quantity_mw > 0.0 else 0.0
                        ),
                    }
                )

        z_ps = math.fsum(ps_terms)
        z_cs = math.fsum(cs_terms)
        total_ps_terms.append(z_ps)
        total_cs_terms.append(z_cs)

        z_entry: dict[str, Any] = {
            "clearing_price_eur_mwh": lam_z,
            "net_position_mw": np_z,
            "total_supply_cleared_mw": math.fsum(s_mw_terms),
            "total_demand_cleared_mw": math.fsum(d_mw_terms),
            "producer_surplus_eur": z_ps,
            "consumer_surplus_eur": z_cs,
            "np_bound_min_dual_eur_mwh": nu_min_vec[z_idx],
            "np_bound_max_dual_eur_mwh": nu_max_vec[z_idx],
        }
        if include_bid_dispatch:
            z_entry["supply_dispatch"] = s_dispatch
            z_entry["demand_dispatch"] = d_dispatch
        zonal_results[z_spec.zone_id] = z_entry

    social_welfare_eur = -lp_sol.objective * mtu_hours
    producer_surplus_eur = math.fsum(total_ps_terms)
    consumer_surplus_eur = math.fsum(total_cs_terms)
    congestion_rent_eur = math.fsum(market_rent_terms)
    cnec_rent_total_eur = math.fsum(cnec_rent_terms)
    np_bound_rent_total_eur = math.fsum(np_bound_rent_terms)

    congestion_rent_residual = abs(
        math.fsum([congestion_rent_eur, -cnec_rent_total_eur, -np_bound_rent_total_eur])
    )
    strong_duality_gap = abs(
        math.fsum(
            [
                social_welfare_eur,
                -producer_surplus_eur,
                -consumer_surplus_eur,
                -congestion_rent_eur,
            ]
        )
    )

    # Exact price-spread identity residual across all zone pairs
    max_spread_residual = 0.0
    for z1 in range(num_zones):
        for z2 in range(z1 + 1, num_zones):
            lhs = zonal_prices_vec[z2] - zonal_prices_vec[z1]
            cnec_spread_terms = [
                active_mu_by_id[cnec.cnec_id] * (cnec.ptdf[z1] - cnec.ptdf[z2])
                for cnec in active_cnecs
            ]
            rhs_spread = math.fsum(
                cnec_spread_terms
                + [
                    nu_min_vec[z2],
                    -nu_max_vec[z2],
                    -nu_min_vec[z1],
                    nu_max_vec[z1],
                ]
            )
            diff = abs(lhs - rhs_spread)
            if diff > max_spread_residual:
                max_spread_residual = diff

    max_price = max(zonal_prices_vec)
    min_price = min(zonal_prices_vec)
    max_price_spread = max_price - min_price
    price_converged = max_price_spread <= _PRICE_CONVERGENCE_TOL
    np_balance_residual = abs(math.fsum(np_vec))

    return {
        "status": "optimal",
        "infeasible_reason": None,
        "mtu_hours": mtu_hours,
        "enforce_minram": market.enforce_minram,
        "social_welfare_eur": social_welfare_eur,
        "consumer_surplus_eur": consumer_surplus_eur,
        "producer_surplus_eur": producer_surplus_eur,
        "congestion_rent_eur": congestion_rent_eur,
        "cnec_congestion_rent_total_eur": cnec_rent_total_eur,
        "np_bound_congestion_rent_eur": np_bound_rent_total_eur,
        "congestion_rent_identity_residual_eur": congestion_rent_residual,
        "max_price_spread_identity_residual_eur_mwh": max_spread_residual,
        "system_lambda_eur_mwh": system_lambda,
        "zonal_prices_eur_mwh": zonal_prices_out,
        "net_positions_mw": net_positions_out,
        "net_position_balance_residual_mw": np_balance_residual,
        "zonal_results": zonal_results,
        "cnec_results": cnec_results,
        "binding_cnecs": binding_cnecs,
        "price_converged": price_converged,
        "max_price_spread_eur_mwh": max_price_spread,
        "minram_summary": minram_summary,
        "solver_diagnostics": {
            "phase1_iterations": lp_sol.phase1_iterations,
            "phase2_iterations": lp_sol.phase2_iterations,
            "primal_residual": lp_sol.primal_residual,
            "dual_residual": lp_sol.dual_residual,
            "strong_duality_gap_eur": strong_duality_gap,
            "used_bland_rule": lp_sol.used_bland_rule,
        },
    }


def _clear_isolated_validated(
    market: _ValidatedMarket,
    *,
    include_bid_dispatch: bool,
) -> dict[str, Any]:
    zonal_results: dict[str, dict[str, Any]] = {}
    zonal_prices: dict[str, float] = {}
    net_positions: dict[str, float] = {}
    welfare_terms: list[float] = []
    ps_terms: list[float] = []
    cs_terms: list[float] = []

    for z_idx, z_spec in enumerate(market.zones):
        z_res = _clear_single_zone_isolated(
            market.supply_by_zone[z_idx],
            market.demand_by_zone[z_idx],
            mtu_hours=market.mtu_hours,
            include_bid_dispatch=include_bid_dispatch,
        )
        zonal_results[z_spec.zone_id] = z_res
        zonal_prices[z_spec.zone_id] = z_res["clearing_price_eur_mwh"]
        net_positions[z_spec.zone_id] = 0.0
        welfare_terms.append(z_res["social_welfare_eur"])
        ps_terms.append(z_res["producer_surplus_eur"])
        cs_terms.append(z_res["consumer_surplus_eur"])

    prices_list = list(zonal_prices.values())
    max_price_spread = (max(prices_list) - min(prices_list)) if prices_list else 0.0

    return {
        "status": "optimal",
        "mtu_hours": market.mtu_hours,
        "social_welfare_eur": math.fsum(welfare_terms),
        "consumer_surplus_eur": math.fsum(cs_terms),
        "producer_surplus_eur": math.fsum(ps_terms),
        "congestion_rent_eur": 0.0,
        "zonal_prices_eur_mwh": zonal_prices,
        "net_positions_mw": net_positions,
        "zonal_results": zonal_results,
        "price_converged": max_price_spread <= _PRICE_CONVERGENCE_TOL,
        "max_price_spread_eur_mwh": max_price_spread,
    }


# ---------------------------------------------------------------------------
# Public API (dict in / dict out, zero side effects, caller-immutable)
# ---------------------------------------------------------------------------
def validate_fbmc_domain(domain: dict[str, Any]) -> dict[str, Any]:
    """Validate an FBMC domain and evaluate EU CEP Art. 16(8) 70% minRAM rules.

    Args:
        domain: Dict containing ``zones``, ``cnecs``, and optional
            ``zonal_bids``, ``np_bounds``, ``minram_fraction`` (default 0.70),
            ``price_floor_eur_mwh`` (default -500.0 EUR/MWh),
            ``price_cap_eur_mwh`` (default 4000.0 EUR/MWh), and ``mtu_hours``
            (default 1.0 h).

    Returns:
        Dict with validated zone list, CNEC RAM breakdown, 70% minRAM
        compliance flags, and total minRAM uplift in MW.
    """
    validated = _validate_market_input(domain, require_bids=False)
    summary = _build_minram_summary(validated.cnecs, validated.minram_fraction)
    return {
        "valid": True,
        "zones": [z.zone_id for z in validated.zones],
        "zone_count": len(validated.zones),
        "presolved_cnec_count": len([c for c in validated.cnecs if c.presolved]),
        "mtu_hours": validated.mtu_hours,
        "price_floor_eur_mwh": validated.price_floor_eur_mwh,
        "price_cap_eur_mwh": validated.price_cap_eur_mwh,
        "minram_summary": summary,
    }


def apply_minram_floor(
    domain: dict[str, Any],
    minram_fraction: float | None = None,
) -> dict[str, Any]:
    """Return a new FBMC domain dict with CNEC RAMs uplifted to the minRAM floor.

    For every CNEC with ``f_max_mw`` defined, sets ``fav_mw`` and ``ram_mw`` so
    that ``RAM = max(raw_RAM, minram_fraction * F_max)``. Does not mutate the
    input dictionary.

    Args:
        domain: FBMC market or domain dict.
        minram_fraction: Optional floor fraction override in ``[0.0, 1.0]``
            (defaults to ``domain.get("minram_fraction", 0.70)``).

    Returns:
        Fresh copy of the domain dict with uplifted CNEC entries and
        ``enforce_minram=True``.
    """
    if not isinstance(domain, dict):
        raise ValueError("domain must be a dict")

    effective_fraction = (
        _require_finite_float(minram_fraction, "minram_fraction")
        if minram_fraction is not None
        else _require_finite_float(
            domain.get("minram_fraction", _DEFAULT_MINRAM_FRACTION),
            "minram_fraction",
        )
    )
    if effective_fraction < 0.0 or effective_fraction > 1.0:
        raise ValueError(
            f"minram_fraction must be in [0.0, 1.0], got {effective_fraction}"
        )

    probe = {**domain, "minram_fraction": effective_fraction, "enforce_minram": True}
    validated = _validate_market_input(probe, require_bids=False)

    new_cnecs: list[dict[str, Any]] = []
    for cnec in validated.cnecs:
        uplift = cnec.minram_uplift_mw or 0.0
        new_fav = math.fsum([cnec.fav_mw, uplift])
        cnec_dict: dict[str, Any] = {
            "cnec_id": cnec.cnec_id,
            "ptdf": {
                validated.zones[z_idx].zone_id: cnec.ptdf[z_idx]
                for z_idx in range(len(validated.zones))
            },
            "f_ref_mw": cnec.f_ref_mw,
            "frm_mw": cnec.frm_mw,
            "fav_mw": new_fav,
            "ram_mw": cnec.ram_mw,
            "presolved": cnec.presolved,
        }
        if cnec.f_max_mw is not None:
            cnec_dict["f_max_mw"] = cnec.f_max_mw
        new_cnecs.append(cnec_dict)

    result: dict[str, Any] = {
        "zones": [
            {
                "zone_id": z.zone_id,
                "np_min_mw": z.np_min_mw,
                "np_max_mw": z.np_max_mw,
            }
            for z in validated.zones
        ],
        "cnecs": new_cnecs,
        "mtu_hours": validated.mtu_hours,
        "price_floor_eur_mwh": validated.price_floor_eur_mwh,
        "price_cap_eur_mwh": validated.price_cap_eur_mwh,
        "minram_fraction": effective_fraction,
        "enforce_minram": True,
    }
    if "zonal_bids" in domain:
        result["zonal_bids"] = {
            z.zone_id: {
                "supply": [
                    {
                        "bid_id": b.bid_id,
                        "price_eur_mwh": b.price_eur_mwh,
                        "quantity_mw": b.quantity_mw,
                    }
                    for b in validated.supply_by_zone[z_idx]
                ],
                "demand": [
                    {
                        "bid_id": b.bid_id,
                        "price_eur_mwh": b.price_eur_mwh,
                        "quantity_mw": b.quantity_mw,
                    }
                    for b in validated.demand_by_zone[z_idx]
                ],
            }
            for z_idx, z in enumerate(validated.zones)
        }
    return result


def clear_isolated_zones(market_input: dict[str, Any]) -> dict[str, Any]:
    """Clear each bidding zone in autarky (NP_z = 0, no cross-border trade).

    Args:
        market_input: Market dict with ``zones``, ``zonal_bids``, and optional
            ``mtu_hours`` (h), ``price_floor_eur_mwh``, ``price_cap_eur_mwh``,
            ``include_bid_dispatch`` (default True).

    Returns:
        Dict containing per-zone autarky clearing prices (EUR/MWh), cleared
        volumes (MW), consumer/producer surplus (EUR), total social welfare
        (EUR), and price convergence metrics.
    """
    validated = _validate_market_input(market_input, require_bids=True)
    include_dispatch = bool(market_input.get("include_bid_dispatch", True))
    return _clear_isolated_validated(validated, include_bid_dispatch=include_dispatch)


def clear_fbmc_market(market_input: dict[str, Any]) -> dict[str, Any]:
    """Clear a single-MTU Flow-Based Market Coupling zonal day-ahead market.

    Maximizes total social welfare subject to zonal balance, system net-position
    balance, presolved CNEC RAM constraints, and optional zonal NP bounds via a
    pure-stdlib Phase-I/Phase-II Bounded-Variable Revised Simplex LP solver.

    Args:
        market_input: Market dict with ``zones``, ``cnecs``, ``zonal_bids``,
            and optional ``np_bounds``, ``mtu_hours`` (h, default 1.0),
            ``price_floor_eur_mwh`` (EUR/MWh, default -500.0),
            ``price_cap_eur_mwh`` (EUR/MWh, default 4000.0),
            ``minram_fraction`` (default 0.70), ``enforce_minram`` (default
            False), and ``include_bid_dispatch`` (default True).

    Returns:
        Dict with solver status, social welfare (EUR), surpluses (EUR), exact
        zonal clearing prices (EUR/MWh), net positions (MW), CNEC flows and
        shadow prices (EUR/MWh), binding CNECs, congestion rent allocation
        (EUR), identity residuals, minRAM summary, and solver diagnostics.
    """
    validated = _validate_market_input(market_input, require_bids=True)
    include_dispatch = bool(market_input.get("include_bid_dispatch", True))
    return _solve_fbmc_validated(validated, include_bid_dispatch=include_dispatch)


def simulate_fbmc_horizon(simulation_input: dict[str, Any]) -> dict[str, Any]:
    """Simulate a multi-period FBMC horizon vs isolated autarky and 70% minRAM.

    Clears each MTU under three configurations:
    1. Isolated zonal autarky baseline (no cross-border coupling).
    2. Actual-RAM FBMC coupled market.
    3. 70% minRAM-enforced FBMC coupled market (EU CEP Art. 16(8)).

    Args:
        simulation_input: Dict with ``zones``, ``periods`` (non-empty list of
            period dicts with ``zonal_bids`` and optional ``cnecs``,
            ``np_bounds``, ``mtu_hours``, ``period_id``), and optional shared
            defaults ``cnecs``, ``np_bounds``, ``mtu_hours`` (default 1.0 h),
            ``minram_fraction`` (default 0.70), ``price_floor_eur_mwh``
            (default -500.0 EUR/MWh), ``price_cap_eur_mwh`` (default 4000.0
            EUR/MWh), ``include_period_details`` (default True), and
            ``include_bid_dispatch`` (default False).

    Returns:
        Dict with scenario KPIs (``isolated_kpis``, ``fbmc_kpis``,
        ``minram70_kpis``), ``baseline_deltas``, ``minram_compliance``, and
        optional per-period results.
    """
    if not isinstance(simulation_input, dict):
        raise ValueError("simulation_input must be a dict")

    raw_periods = simulation_input.get("periods")
    if not isinstance(raw_periods, list) or not raw_periods:
        raise ValueError("periods must be a non-empty list")

    default_mtu = _require_finite_float(
        simulation_input.get("mtu_hours", _DEFAULT_MTU_HOURS), "mtu_hours"
    )
    if default_mtu <= 0.0:
        raise ValueError(f"mtu_hours must be > 0, got {default_mtu}")

    price_floor = _require_finite_float(
        simulation_input.get("price_floor_eur_mwh", _DEFAULT_PRICE_FLOOR_EUR_MWH),
        "price_floor_eur_mwh",
    )
    price_cap = _require_finite_float(
        simulation_input.get("price_cap_eur_mwh", _DEFAULT_PRICE_CAP_EUR_MWH),
        "price_cap_eur_mwh",
    )
    if price_floor > price_cap:
        raise ValueError(
            f"price_floor_eur_mwh ({price_floor}) must be <= price_cap_eur_mwh ({price_cap})"
        )

    minram_fraction = _require_finite_float(
        simulation_input.get("minram_fraction", _DEFAULT_MINRAM_FRACTION),
        "minram_fraction",
    )
    if minram_fraction < 0.0 or minram_fraction > 1.0:
        raise ValueError(
            f"minram_fraction must be in [0.0, 1.0], got {minram_fraction}"
        )

    include_details = bool(simulation_input.get("include_period_details", True))
    include_dispatch = bool(simulation_input.get("include_bid_dispatch", False))

    base_zones, base_zone_index = _validate_zones(
        simulation_input.get("zones"), simulation_input.get("np_bounds")
    )
    zone_ids = [z.zone_id for z in base_zones]

    default_raw_cnecs = simulation_input.get("cnecs")
    default_cnecs_raw_mode = (
        _validate_cnecs(
            default_raw_cnecs,
            base_zones,
            base_zone_index,
            minram_fraction=minram_fraction,
            enforce_minram=False,
        )
        if default_raw_cnecs is not None
        else None
    )
    default_cnecs_minram_mode = (
        _validate_cnecs(
            default_raw_cnecs,
            base_zones,
            base_zone_index,
            minram_fraction=minram_fraction,
            enforce_minram=True,
        )
        if default_raw_cnecs is not None
        else None
    )

    # Accumulators
    total_hours_terms: list[float] = []

    iso_welfare_terms: list[float] = []
    iso_cs_terms: list[float] = []
    iso_ps_terms: list[float] = []
    iso_price_w_terms: dict[str, list[float]] = {z: [] for z in zone_ids}
    iso_spread_w_terms: list[float] = []
    iso_converged_count = 0

    def _new_coupled_acc() -> dict[str, Any]:
        return {
            "feasible_count": 0,
            "infeasible_count": 0,
            "iteration_limit_count": 0,
            "feasible_hours": [],
            "welfare": [],
            "cs": [],
            "ps": [],
            "rent": [],
            "cnec_rent": [],
            "np_bound_rent": [],
            "rent_by_cnec": {},
            "binding_hours_by_cnec": {},
            "binding_periods_by_cnec": {},
            "price_w": {z: [] for z in zone_ids},
            "spread_w": [],
            "converged_count": 0,
            "net_export_mwh": {z: [] for z in zone_ids},
            "gross_export_mwh": {z: [] for z in zone_ids},
            "gross_import_mwh": {z: [] for z in zone_ids},
            "cross_zonal_mwh": [],
        }

    fbmc_acc = _new_coupled_acc()
    minram_acc = _new_coupled_acc()

    delta_fbmc_vs_iso_terms: list[float] = []
    delta_minram_vs_fbmc_terms: list[float] = []
    delta_minram_vs_iso_terms: list[float] = []
    unlocked_feasible_periods = 0
    all_fbmc_dom_iso = True
    all_minram_dom_fbmc = True

    total_cnec_obs = 0
    compliant_cnec_obs = 0
    fully_compliant_periods = 0
    uplift_mwh_terms: list[float] = []
    cnec_obs_counts: dict[str, int] = {}
    cnec_compliant_counts: dict[str, int] = {}

    period_details: list[dict[str, Any]] = []

    def _accumulate_coupled(
        acc: dict[str, Any],
        res: dict[str, Any],
        p_hours: float,
    ) -> None:
        if res["status"] != "optimal":
            if res["status"] == "iteration_limit":
                acc["iteration_limit_count"] += 1
            else:
                acc["infeasible_count"] += 1
            return
        acc["feasible_count"] += 1
        acc["feasible_hours"].append(p_hours)
        acc["welfare"].append(res["social_welfare_eur"])
        acc["cs"].append(res["consumer_surplus_eur"])
        acc["ps"].append(res["producer_surplus_eur"])
        acc["rent"].append(res["congestion_rent_eur"])
        acc["cnec_rent"].append(res["cnec_congestion_rent_total_eur"])
        acc["np_bound_rent"].append(res["np_bound_congestion_rent_eur"])
        acc["spread_w"].append(res["max_price_spread_eur_mwh"] * p_hours)
        if res["price_converged"]:
            acc["converged_count"] += 1

        z_prices = res["zonal_prices_eur_mwh"]
        nps = res["net_positions_mw"]
        abs_np_terms: list[float] = []
        for z_id in zone_ids:
            acc["price_w"][z_id].append(z_prices[z_id] * p_hours)
            np_mwh = nps[z_id] * p_hours
            acc["net_export_mwh"][z_id].append(np_mwh)
            if np_mwh > 0.0:
                acc["gross_export_mwh"][z_id].append(np_mwh)
            elif np_mwh < 0.0:
                acc["gross_import_mwh"][z_id].append(-np_mwh)
            abs_np_terms.append(abs(np_mwh))
        acc["cross_zonal_mwh"].append(0.5 * math.fsum(abs_np_terms))

        for c_id, c_res in res["cnec_results"].items():
            if c_id not in acc["rent_by_cnec"]:
                acc["rent_by_cnec"][c_id] = []
                acc["binding_hours_by_cnec"][c_id] = []
                acc["binding_periods_by_cnec"][c_id] = 0
            acc["rent_by_cnec"][c_id].append(c_res["congestion_rent_eur"])
            if c_res["is_binding"]:
                acc["binding_hours_by_cnec"][c_id].append(p_hours)
                acc["binding_periods_by_cnec"][c_id] += 1

    for idx, raw_period in enumerate(raw_periods):
        if not isinstance(raw_period, dict):
            raise ValueError(f"periods[{idx}] must be a dict")

        period_id = raw_period.get("period_id", idx)
        p_hours = _require_finite_float(
            raw_period.get("mtu_hours", default_mtu), f"periods[{idx}].mtu_hours"
        )
        if p_hours <= 0.0:
            raise ValueError(f"periods[{idx}].mtu_hours must be > 0, got {p_hours}")
        total_hours_terms.append(p_hours)

        if "np_bounds" in raw_period:
            p_zones, p_zone_index = _validate_zones(
                simulation_input.get("zones"), raw_period["np_bounds"]
            )
        else:
            p_zones, p_zone_index = base_zones, base_zone_index

        if "cnecs" in raw_period:
            cnecs_raw = _validate_cnecs(
                raw_period["cnecs"],
                p_zones,
                p_zone_index,
                minram_fraction=minram_fraction,
                enforce_minram=False,
            )
            cnecs_minram = _validate_cnecs(
                raw_period["cnecs"],
                p_zones,
                p_zone_index,
                minram_fraction=minram_fraction,
                enforce_minram=True,
            )
        elif (
            default_cnecs_raw_mode is not None and default_cnecs_minram_mode is not None
        ):
            cnecs_raw = default_cnecs_raw_mode
            cnecs_minram = default_cnecs_minram_mode
        else:
            cnecs_raw = ()
            cnecs_minram = ()

        supply_by_zone, demand_by_zone = _validate_bids(
            raw_period.get("zonal_bids"),
            p_zones,
            p_zone_index,
            price_floor=price_floor,
            price_cap=price_cap,
        )

        # Record minRAM compliance across period CNECs
        period_all_compliant = True
        any_active_uplift = False
        any_non_presolved_uplift = False
        for cnec in cnecs_raw:
            if cnec.f_max_mw is not None and cnec.minram_compliant is not None:
                total_cnec_obs += 1
                cnec_obs_counts[cnec.cnec_id] = cnec_obs_counts.get(cnec.cnec_id, 0) + 1
                if cnec.minram_compliant:
                    compliant_cnec_obs += 1
                    cnec_compliant_counts[cnec.cnec_id] = (
                        cnec_compliant_counts.get(cnec.cnec_id, 0) + 1
                    )
                else:
                    period_all_compliant = False
                if cnec.minram_uplift_mw is not None and cnec.minram_uplift_mw > 0.0:
                    uplift_mwh_terms.append(cnec.minram_uplift_mw * p_hours)
                    if cnec.presolved:
                        any_active_uplift = True
                    else:
                        any_non_presolved_uplift = True
        if period_all_compliant:
            fully_compliant_periods += 1

        market_raw = _ValidatedMarket(
            zones=p_zones,
            zone_index=p_zone_index,
            cnecs=cnecs_raw,
            supply_by_zone=supply_by_zone,
            demand_by_zone=demand_by_zone,
            mtu_hours=p_hours,
            price_floor_eur_mwh=price_floor,
            price_cap_eur_mwh=price_cap,
            minram_fraction=minram_fraction,
            enforce_minram=False,
        )

        # 1. Isolated baseline
        iso_res = _clear_isolated_validated(
            market_raw, include_bid_dispatch=include_dispatch
        )
        iso_welfare_terms.append(iso_res["social_welfare_eur"])
        iso_cs_terms.append(iso_res["consumer_surplus_eur"])
        iso_ps_terms.append(iso_res["producer_surplus_eur"])
        iso_spread_w_terms.append(iso_res["max_price_spread_eur_mwh"] * p_hours)
        if iso_res["price_converged"]:
            iso_converged_count += 1
        for z_id in zone_ids:
            iso_price_w_terms[z_id].append(
                iso_res["zonal_prices_eur_mwh"][z_id] * p_hours
            )

        # 2. Actual-RAM FBMC clearing
        fbmc_res = _solve_fbmc_validated(
            market_raw, include_bid_dispatch=include_dispatch
        )
        _accumulate_coupled(fbmc_acc, fbmc_res, p_hours)

        # 3. 70% minRAM-enforced FBMC clearing (reuse fbmc_res when no uplift!)
        if any_active_uplift:
            market_minram = _ValidatedMarket(
                zones=p_zones,
                zone_index=p_zone_index,
                cnecs=cnecs_minram,
                supply_by_zone=supply_by_zone,
                demand_by_zone=demand_by_zone,
                mtu_hours=p_hours,
                price_floor_eur_mwh=price_floor,
                price_cap_eur_mwh=price_cap,
                minram_fraction=minram_fraction,
                enforce_minram=True,
            )
            minram_res = _solve_fbmc_validated(
                market_minram, include_bid_dispatch=include_dispatch
            )
        else:
            if any_non_presolved_uplift and fbmc_res["status"] == "optimal":
                updated_cnec_results: dict[str, dict[str, Any]] = {}
                for c_min in cnecs_minram:
                    orig_c_res = fbmc_res["cnec_results"][c_min.cnec_id]
                    if not c_min.presolved and c_min.ram_mw != orig_c_res["ram_mw"]:
                        flow_mw = orig_c_res["flow_mw"]
                        new_ram = c_min.ram_mw
                        updated_cnec_results[c_min.cnec_id] = {
                            **orig_c_res,
                            "ram_mw": new_ram,
                            "slack_mw": math.fsum([new_ram, -flow_mw]),
                            "utilization_ratio": (
                                flow_mw / new_ram if new_ram > 0.0 else None
                            ),
                        }
                    else:
                        updated_cnec_results[c_min.cnec_id] = orig_c_res
                minram_res = {
                    **fbmc_res,
                    "enforce_minram": True,
                    "cnec_results": updated_cnec_results,
                }
            else:
                minram_res = {**fbmc_res, "enforce_minram": True}
        _accumulate_coupled(minram_acc, minram_res, p_hours)

        # Baseline deltas & dominance tracking
        gain_fbmc_iso: float | None = None
        gain_minram_fbmc: float | None = None
        if fbmc_res["status"] == "optimal":
            gain_fbmc_iso = math.fsum(
                [fbmc_res["social_welfare_eur"], -iso_res["social_welfare_eur"]]
            )
            delta_fbmc_vs_iso_terms.append(gain_fbmc_iso)
            if gain_fbmc_iso < -1e-7:
                all_fbmc_dom_iso = False

        if minram_res["status"] == "optimal":
            gain_minram_iso = math.fsum(
                [minram_res["social_welfare_eur"], -iso_res["social_welfare_eur"]]
            )
            delta_minram_vs_iso_terms.append(gain_minram_iso)
            if fbmc_res["status"] == "optimal":
                gain_minram_fbmc = math.fsum(
                    [
                        minram_res["social_welfare_eur"],
                        -fbmc_res["social_welfare_eur"],
                    ]
                )
                delta_minram_vs_fbmc_terms.append(gain_minram_fbmc)
                if gain_minram_fbmc < -1e-7:
                    all_minram_dom_fbmc = False
            elif fbmc_res["status"] == "infeasible":
                unlocked_feasible_periods += 1

        if include_details:
            period_details.append(
                {
                    "period_id": period_id,
                    "mtu_hours": p_hours,
                    "isolated": iso_res,
                    "fbmc": fbmc_res,
                    "minram70": minram_res,
                    "welfare_gain_fbmc_vs_isolated_eur": gain_fbmc_iso,
                    "welfare_gain_minram70_vs_fbmc_eur": gain_minram_fbmc,
                }
            )

    period_count = len(raw_periods)
    total_hours = math.fsum(total_hours_terms)

    def _finalize_coupled_kpis(acc: dict[str, Any]) -> dict[str, Any]:
        f_count = acc["feasible_count"]
        f_hours = math.fsum(acc["feasible_hours"])
        avg_prices = (
            {z: math.fsum(acc["price_w"][z]) / f_hours for z in zone_ids}
            if f_hours > 0.0
            else {}
        )
        conv_rate = (100.0 * acc["converged_count"] / f_count) if f_count > 0 else 0.0
        avg_spread = math.fsum(acc["spread_w"]) / f_hours if f_hours > 0.0 else 0.0
        return {
            "feasible_periods": f_count,
            "infeasible_periods": acc["infeasible_count"],
            "iteration_limit_periods": acc["iteration_limit_count"],
            "total_welfare_eur": math.fsum(acc["welfare"]),
            "total_consumer_surplus_eur": math.fsum(acc["cs"]),
            "total_producer_surplus_eur": math.fsum(acc["ps"]),
            "total_congestion_rent_eur": math.fsum(acc["rent"]),
            "total_cnec_congestion_rent_eur": math.fsum(acc["cnec_rent"]),
            "total_np_bound_congestion_rent_eur": math.fsum(acc["np_bound_rent"]),
            "congestion_rent_by_cnec_eur": {
                c_id: math.fsum(vals) for c_id, vals in acc["rent_by_cnec"].items()
            },
            "binding_hours_by_cnec": {
                c_id: math.fsum(vals)
                for c_id, vals in acc["binding_hours_by_cnec"].items()
            },
            "binding_periods_by_cnec": dict(acc["binding_periods_by_cnec"]),
            "average_zonal_prices_eur_mwh": avg_prices,
            "price_convergence_rate_pct": conv_rate,
            "average_max_price_spread_eur_mwh": avg_spread,
            "total_net_export_mwh_by_zone": {
                z: math.fsum(acc["net_export_mwh"][z]) for z in zone_ids
            },
            "gross_export_mwh_by_zone": {
                z: math.fsum(acc["gross_export_mwh"][z]) for z in zone_ids
            },
            "gross_import_mwh_by_zone": {
                z: math.fsum(acc["gross_import_mwh"][z]) for z in zone_ids
            },
            "total_cross_zonal_exchange_mwh": math.fsum(acc["cross_zonal_mwh"]),
        }

    iso_conv_rate = 100.0 * iso_converged_count / period_count
    iso_avg_spread = math.fsum(iso_spread_w_terms) / total_hours
    isolated_kpis = {
        "total_welfare_eur": math.fsum(iso_welfare_terms),
        "total_consumer_surplus_eur": math.fsum(iso_cs_terms),
        "total_producer_surplus_eur": math.fsum(iso_ps_terms),
        "average_zonal_prices_eur_mwh": {
            z: math.fsum(iso_price_w_terms[z]) / total_hours for z in zone_ids
        },
        "price_convergence_rate_pct": iso_conv_rate,
        "average_max_price_spread_eur_mwh": iso_avg_spread,
    }

    fbmc_kpis = _finalize_coupled_kpis(fbmc_acc)
    minram70_kpis = _finalize_coupled_kpis(minram_acc)

    compliance_rate = (
        100.0 * compliant_cnec_obs / total_cnec_obs if total_cnec_obs > 0 else 100.0
    )
    per_cnec_compliance = {
        c_id: 100.0 * cnec_compliant_counts.get(c_id, 0) / obs_cnt
        for c_id, obs_cnt in cnec_obs_counts.items()
    }

    return {
        "period_count": period_count,
        "feasible_fbmc_periods": fbmc_acc["feasible_count"],
        "infeasible_fbmc_periods": fbmc_acc["infeasible_count"],
        "iteration_limit_fbmc_periods": fbmc_acc["iteration_limit_count"],
        "feasible_minram70_periods": minram_acc["feasible_count"],
        "infeasible_minram70_periods": minram_acc["infeasible_count"],
        "iteration_limit_minram70_periods": minram_acc["iteration_limit_count"],
        "total_mtu_hours": total_hours,
        "isolated_kpis": isolated_kpis,
        "fbmc_kpis": fbmc_kpis,
        "minram70_kpis": minram70_kpis,
        "baseline_deltas": {
            "fbmc_vs_isolated_welfare_gain_eur": math.fsum(delta_fbmc_vs_iso_terms),
            "minram70_vs_fbmc_welfare_gain_eur": math.fsum(delta_minram_vs_fbmc_terms),
            "minram70_vs_isolated_welfare_gain_eur": math.fsum(
                delta_minram_vs_iso_terms
            ),
            "fbmc_vs_isolated_price_convergence_delta_pp": math.fsum(
                [fbmc_kpis["price_convergence_rate_pct"], -iso_conv_rate]
            ),
            "minram70_vs_fbmc_price_convergence_delta_pp": math.fsum(
                [
                    minram70_kpis["price_convergence_rate_pct"],
                    -fbmc_kpis["price_convergence_rate_pct"],
                ]
            ),
            "fbmc_vs_isolated_spread_reduction_eur_mwh": math.fsum(
                [iso_avg_spread, -fbmc_kpis["average_max_price_spread_eur_mwh"]]
            ),
            "minram70_vs_fbmc_spread_reduction_eur_mwh": math.fsum(
                [
                    fbmc_kpis["average_max_price_spread_eur_mwh"],
                    -minram70_kpis["average_max_price_spread_eur_mwh"],
                ]
            ),
            "minram70_vs_fbmc_congestion_rent_delta_eur": math.fsum(
                [
                    minram70_kpis["total_congestion_rent_eur"],
                    -fbmc_kpis["total_congestion_rent_eur"],
                ]
            ),
            "minram70_unlocked_feasible_periods": unlocked_feasible_periods,
            "all_feasible_periods_fbmc_dominates_isolated": all_fbmc_dom_iso,
            "all_feasible_periods_minram70_dominates_fbmc": all_minram_dom_fbmc,
        },
        "minram_compliance": {
            "minram_fraction": minram_fraction,
            "total_cnec_observations": total_cnec_obs,
            "compliant_cnec_observations": compliant_cnec_obs,
            "non_compliant_cnec_observations": total_cnec_obs - compliant_cnec_obs,
            "compliance_rate_pct": compliance_rate,
            "fully_compliant_periods": fully_compliant_periods,
            "total_minram_uplift_mw_hours": math.fsum(uplift_mwh_terms),
            "per_cnec_compliance_rate_pct": per_cnec_compliance,
        },
        "periods": period_details if include_details else [],
    }
