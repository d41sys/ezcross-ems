"""EU RED II / EMD 2024/1711 energy community sharing allocation & settlement engine.

Pure, deterministic Python stdlib calculation module implementing:
1. Collective self-consumption energy sharing allocation keys grounded in
   EU Directive (EU) 2018/2001 (RED II Art. 22) and Directive (EU) 2024/1711
   (Electricity Market Design reform Art. 15a):
   - ``static``: fixed contractual shares summing to 1.0.
   - ``dynamic_proportional``: interval-by-interval proportional-to-net-demand
     allocation with iterative cap-and-overflow redistribution.
   - ``priority_weighted``: deterministic tiered allocation (lower integer tier
     = higher priority, e.g., vulnerable/critical loads first), proportional
     within each tier before spilling remaining pool to lower tiers.
2. Community bill settlement with exact financial conservation and Individual
   Rationality checks across hourly (8,760-step) and 15-minute (35,040-step)
   annual horizons.
3. Cooperative game-theory Shapley value surplus allocation: exact O(N * 2^N)
   for N <= 12 (with Efficiency, Individual Rationality, and Core Stability
   checks) and deterministic seeded Monte-Carlo permutation Shapley for N > 12.
4. Distributional fairness metrics: Jain's Fairness Index and Gini coefficient
   across member savings and savings-per-kWh.
5. Unified ``evaluate_energy_sharing`` orchestrator with conservation receipt.

All functions are side-effect free: no DB, ORM, FastAPI, Pydantic, numpy, or
I/O dependencies. Summations use ``math.fsum`` and reconciliation checks use
magnitude-scaled ``math.isclose``.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from typing import Any, Literal

AllocationKeyType = Literal["static", "dynamic_proportional", "priority_weighted"]

_VALID_KEY_TYPES: frozenset[str] = frozenset(
    {"static", "dynamic_proportional", "priority_weighted"}
)
_EXACT_SHAPLEY_MAX_MEMBERS: int = 12
_DEFAULT_SHAPLEY_SEED: int = 42
_DEFAULT_SHAPLEY_SAMPLES: int = 2000
_REL_TOL: float = 1e-9
_ABS_TOL: float = 1e-12


# ---------------------------------------------------------------------------
# Numerical & validation helpers
# ---------------------------------------------------------------------------


def _isclose_scaled(a: float, b: float, scale: float = 1.0) -> bool:
    """Compare two finite floats with relative tolerance and scaled abs_tol."""
    eff_scale = max(1.0, abs(scale), abs(a), abs(b))
    return math.isclose(a, b, rel_tol=_REL_TOL, abs_tol=_ABS_TOL * eff_scale)


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    allow_negative: bool = False,
) -> float:
    """Validate a scalar number as a finite float, rejecting bool/NaN/Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if not allow_negative and result < 0.0:
        raise ValueError(f"{name} must be non-negative, got {result}")
    return result


def _validate_non_bool_int(
    value: Any,
    name: str,
    *,
    minimum: int = 0,
) -> int:
    """Validate an integer parameter, explicitly rejecting booleans and floats."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


def _validate_float_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    allow_negative: bool = False,
) -> list[float]:
    """Validate a non-empty sequence of finite floats."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) must match horizon length ({expected_len})"
        )
    return [
        _validate_finite_float(item, f"{name}[{idx}]", allow_negative=allow_negative)
        for idx, item in enumerate(value)
    ]


def _resolve_tariff_series(
    value: Any,
    name: str,
    horizon: int,
    *,
    allow_negative: bool = False,
) -> list[float]:
    """Resolve a scalar or length-T sequence tariff into a length-T float list."""
    if isinstance(value, (str, bytes)):
        raise ValueError(f"{name} must be a finite number or sequence of numbers")
    if isinstance(value, Sequence):
        return _validate_float_series(
            value,
            name,
            expected_len=horizon,
            allow_negative=allow_negative,
        )
    scalar = _validate_finite_float(value, name, allow_negative=allow_negative)
    return [scalar] * horizon


def _parse_payload_dict(payload: Any, func_name: str) -> dict[str, Any]:
    """Ensure the top-level input payload is a dict."""
    if not isinstance(payload, dict):
        raise ValueError(f"{func_name} expects a dict payload")
    return payload


def _parse_members_and_profiles(
    payload: dict[str, Any],
    *,
    require_static_shares: bool,
) -> tuple[
    list[str],
    list[list[float]],
    list[list[float]],
    list[float] | None,
    list[int],
    list[float],
    int,
]:
    """Validate and extract member profiles, shares, tiers, and community gen."""
    raw_members = payload.get("members")
    if isinstance(raw_members, (str, bytes)) or not isinstance(raw_members, Sequence):
        raise ValueError("members must be a non-empty sequence of member dicts")
    if len(raw_members) == 0:
        raise ValueError("members must not be empty")

    member_ids: list[str] = []
    seen_ids: set[str] = set()
    demands: list[list[float]] = []
    generations: list[list[float]] = []
    raw_shares: list[float | None] = []
    priority_tiers: list[int] = []
    horizon: int | None = None

    for idx, entry in enumerate(raw_members):
        if not isinstance(entry, dict):
            raise ValueError(f"members[{idx}] must be a dict")
        raw_id = entry.get("member_id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(f"members[{idx}].member_id must be a non-empty string")
        if raw_id in seen_ids:
            raise ValueError(f"Duplicate member_id: {raw_id!r}")
        seen_ids.add(raw_id)
        member_ids.append(raw_id)

        if "demand_kwh" not in entry:
            raise ValueError(f"members[{idx}].demand_kwh is required")
        demand = _validate_float_series(
            entry["demand_kwh"],
            f"members[{idx}].demand_kwh",
            expected_len=horizon,
        )
        if horizon is None:
            horizon = len(demand)
        demands.append(demand)

        if "generation_kwh" in entry and entry["generation_kwh"] is not None:
            gen = _validate_float_series(
                entry["generation_kwh"],
                f"members[{idx}].generation_kwh",
                expected_len=horizon,
            )
        else:
            gen = [0.0] * horizon
        generations.append(gen)

        if "static_share" in entry and entry["static_share"] is not None:
            share = _validate_finite_float(
                entry["static_share"],
                f"members[{idx}].static_share",
            )
            raw_shares.append(share)
        else:
            raw_shares.append(None)

        if "priority_tier" in entry and entry["priority_tier"] is not None:
            tier = _validate_non_bool_int(
                entry["priority_tier"],
                f"members[{idx}].priority_tier",
                minimum=0,
            )
        else:
            tier = 1
        priority_tiers.append(tier)

    assert horizon is not None

    static_shares: list[float] | None = None
    if require_static_shares:
        if any(s is None for s in raw_shares):
            raise ValueError(
                "static_share is required for every member when key_type='static'"
            )
        shares_resolved = [s for s in raw_shares if s is not None]
        share_sum = math.fsum(shares_resolved)
        if not math.isclose(share_sum, 1.0, rel_tol=_REL_TOL, abs_tol=1e-9):
            raise ValueError(
                f"static_share values must sum to 1.0, got {share_sum:.12g}"
            )
        static_shares = shares_resolved
    elif all(s is not None for s in raw_shares):
        shares_resolved = [s for s in raw_shares if s is not None]
        if math.isclose(
            math.fsum(shares_resolved), 1.0, rel_tol=_REL_TOL, abs_tol=1e-9
        ):
            static_shares = shares_resolved

    raw_comm_gen = payload.get("community_generation_kwh")
    if raw_comm_gen is not None:
        community_gen = _validate_float_series(
            raw_comm_gen,
            "community_generation_kwh",
            expected_len=horizon,
        )
    else:
        community_gen = [0.0] * horizon

    return (
        member_ids,
        demands,
        generations,
        static_shares,
        priority_tiers,
        community_gen,
        horizon,
    )


def _compute_net_profiles(
    demands: list[list[float]],
    generations: list[list[float]],
    horizon: int,
) -> tuple[list[list[float]], list[list[float]], list[list[float]]]:
    """Compute behind-the-meter own self-consumption, net demand, and surplus."""
    n_members = len(demands)
    own_sc: list[list[float]] = []
    net_demands: list[list[float]] = []
    surpluses: list[list[float]] = []

    for i in range(n_members):
        d_series = demands[i]
        g_series = generations[i]
        m_own: list[float] = [0.0] * horizon
        m_net: list[float] = [0.0] * horizon
        m_sur: list[float] = [0.0] * horizon
        for t in range(horizon):
            d_val = d_series[t]
            g_val = g_series[t]
            sc_val = d_val if d_val <= g_val else g_val
            m_own[t] = sc_val
            m_net[t] = d_val - sc_val
            m_sur[t] = g_val - sc_val
        own_sc.append(m_own)
        net_demands.append(m_net)
        surpluses.append(m_sur)

    return own_sc, net_demands, surpluses


def _allocate_proportional_capped(
    pool_amount: float,
    demands: list[float],
) -> list[float]:
    """Allocate pool_amount proportionally to demands with iterative cap redistribution.

    Guarantees ``0.0 <= alloc[i] <= demands[i]`` for every participant and
    ``math.fsum(alloc) == min(pool_amount, math.fsum(demands))`` to machine
    precision.
    """
    n = len(demands)
    if pool_amount <= 0.0 or n == 0:
        return [0.0] * n

    total_dem = math.fsum(demands)
    if total_dem <= 0.0:
        return [0.0] * n
    if pool_amount >= total_dem:
        return list(demands)

    alloc = [0.0] * n
    remaining = pool_amount
    active = [i for i, d in enumerate(demands) if d > 0.0]

    while remaining > 0.0 and active:
        active_headroom = math.fsum(demands[i] - alloc[i] for i in active)
        if active_headroom <= 0.0:
            break
        if remaining >= active_headroom:
            for i in active:
                alloc[i] = demands[i]
            break

        next_active: list[int] = []
        step_grants: list[float] = []
        any_capped = False
        for i in active:
            headroom = demands[i] - alloc[i]
            share = remaining * (headroom / active_headroom)
            if share >= headroom:
                alloc[i] = demands[i]
                step_grants.append(headroom)
                any_capped = True
            else:
                alloc[i] += share
                step_grants.append(share)
                next_active.append(i)

        used = math.fsum(step_grants)
        remaining = max(0.0, remaining - used)
        if not any_capped or used <= 0.0:
            break
        active = next_active

    return alloc


# ---------------------------------------------------------------------------
# 1. EU RED II / EMD 2024/1711 Energy Sharing Allocation Keys
# ---------------------------------------------------------------------------


def allocate_shared_energy(payload: dict[str, Any]) -> dict[str, Any]:
    """Allocate collective renewable generation across community members.

    Implements EU Directive (EU) 2018/2001 (RED II Art. 22) and Directive
    (EU) 2024/1711 (EMD Art. 15a) sharing allocation keys: ``static``,
    ``dynamic_proportional``, and ``priority_weighted``.

    Behind-the-meter self-consumption is accounted first for each member;
    remaining member surpluses combine with optional ``community_generation_kwh``
    to form the sharable community pool at each timestep.

    Args:
        payload: Dict with ``members`` (list of dicts with ``member_id``,
            ``demand_kwh`` [kWh], optional ``generation_kwh`` [kWh],
            ``static_share`` [0..1], ``priority_tier`` [int >= 0]), optional
            ``community_generation_kwh`` [kWh], and ``key_type``
            (``"static"`` | ``"dynamic_proportional"`` | ``"priority_weighted"``).

    Returns:
        Dict with per-member allocation & balance series, community pool/export
        totals, and exact energy balance reconciliation checks.
    """
    data = _parse_payload_dict(payload, "allocate_shared_energy")
    raw_key_type = data.get("key_type", "dynamic_proportional")
    if not isinstance(raw_key_type, str) or raw_key_type not in _VALID_KEY_TYPES:
        raise ValueError(
            f"key_type must be one of {sorted(_VALID_KEY_TYPES)}, got {raw_key_type!r}"
        )
    key_type: AllocationKeyType = raw_key_type  # type: ignore[assignment]

    (
        member_ids,
        demands,
        generations,
        static_shares,
        priority_tiers,
        community_gen,
        horizon,
    ) = _parse_members_and_profiles(
        data,
        require_static_shares=(key_type == "static"),
    )

    n_members = len(member_ids)
    own_sc, net_demands, member_surpluses = _compute_net_profiles(
        demands, generations, horizon
    )

    allocations: list[list[float]] = [[0.0] * horizon for _ in range(n_members)]
    grid_imports: list[list[float]] = [[0.0] * horizon for _ in range(n_members)]
    shared_exports: list[list[float]] = [[0.0] * horizon for _ in range(n_members)]
    member_grid_exports: list[list[float]] = [[0.0] * horizon for _ in range(n_members)]

    pool_series: list[float] = [0.0] * horizon
    total_net_demand_series: list[float] = [0.0] * horizon
    total_allocated_series: list[float] = [0.0] * horizon
    grid_export_series: list[float] = [0.0] * horizon
    total_grid_import_series: list[float] = [0.0] * horizon
    community_shared_supply_series: list[float] = [0.0] * horizon
    community_grid_export_series: list[float] = [0.0] * horizon

    # Pre-group member indices by priority tier (ascending = higher priority)
    tier_groups: list[list[int]] = []
    if key_type == "priority_weighted":
        tier_map: dict[int, list[int]] = {}
        for idx, tier in enumerate(priority_tiers):
            tier_map.setdefault(tier, []).append(idx)
        tier_groups = [tier_map[t_key] for t_key in sorted(tier_map)]

    norm_static_shares: list[float] = []
    if key_type == "static":
        assert static_shares is not None
        share_sum = math.fsum(static_shares)
        norm_static_shares = [s / share_sum for s in static_shares]

    timestep_balance_ok = True
    max_pool_residual = 0.0
    max_demand_residual = 0.0

    for t in range(horizon):
        surplus_t = [member_surpluses[i][t] for i in range(n_members)]
        net_dem_t = [net_demands[i][t] for i in range(n_members)]
        member_surplus_sum_t = math.fsum(surplus_t)
        pool_t = community_gen[t] + member_surplus_sum_t
        total_net_dem_t = math.fsum(net_dem_t)

        pool_series[t] = pool_t
        total_net_demand_series[t] = total_net_dem_t

        alloc_t: list[float]
        if pool_t <= 0.0 or total_net_dem_t <= 0.0:
            alloc_t = [0.0] * n_members
        elif key_type == "static":
            alloc_t = [
                min(net_dem_t[i], norm_static_shares[i] * pool_t)
                for i in range(n_members)
            ]
            # Guard against 1-ULP overshoot above pool_t
            raw_sum = math.fsum(alloc_t)
            if raw_sum > pool_t:
                factor = pool_t / raw_sum
                alloc_t = [min(net_dem_t[i], a * factor) for i, a in enumerate(alloc_t)]
        elif key_type == "dynamic_proportional":
            alloc_t = _allocate_proportional_capped(pool_t, net_dem_t)
        else:
            alloc_t = [0.0] * n_members
            rem_pool = pool_t
            for group in tier_groups:
                if rem_pool <= 0.0:
                    break
                group_dems = [net_dem_t[i] for i in group]
                group_alloc = _allocate_proportional_capped(rem_pool, group_dems)
                for local_idx, member_idx in enumerate(group):
                    alloc_t[member_idx] = group_alloc[local_idx]
                rem_pool = max(0.0, rem_pool - math.fsum(group_alloc))

        total_alloc_t = math.fsum(alloc_t)
        grid_export_t = max(0.0, pool_t - total_alloc_t)
        utilization_t = (total_alloc_t / pool_t) if pool_t > 0.0 else 0.0

        grid_imp_t: list[float] = [0.0] * n_members
        for i in range(n_members):
            a_val = alloc_t[i]
            allocations[i][t] = a_val
            imp_val = max(0.0, net_dem_t[i] - a_val)
            grid_imports[i][t] = imp_val
            grid_imp_t[i] = imp_val

            s_export = surplus_t[i] * utilization_t
            shared_exports[i][t] = s_export
            member_grid_exports[i][t] = max(0.0, surplus_t[i] - s_export)

        comm_shared_t = community_gen[t] * utilization_t
        community_shared_supply_series[t] = comm_shared_t
        community_grid_export_series[t] = max(0.0, community_gen[t] - comm_shared_t)

        total_imp_t = math.fsum(grid_imp_t)
        total_allocated_series[t] = total_alloc_t
        grid_export_series[t] = grid_export_t
        total_grid_import_series[t] = total_imp_t

        pool_res = abs((total_alloc_t + grid_export_t) - pool_t)
        dem_res = abs((total_alloc_t + total_imp_t) - total_net_dem_t)
        if pool_res > max_pool_residual:
            max_pool_residual = pool_res
        if dem_res > max_demand_residual:
            max_demand_residual = dem_res

        if not (
            _isclose_scaled(total_alloc_t + grid_export_t, pool_t, scale=pool_t)
            and _isclose_scaled(
                total_alloc_t + total_imp_t, total_net_dem_t, scale=total_net_dem_t
            )
        ):
            timestep_balance_ok = False

        if key_type in ("dynamic_proportional", "priority_weighted"):
            expected_alloc_t = min(pool_t, total_net_dem_t)
            if not _isclose_scaled(
                total_alloc_t, expected_alloc_t, scale=max(pool_t, total_net_dem_t)
            ):
                timestep_balance_ok = False

    total_pool_kwh = math.fsum(pool_series)
    total_net_demand_kwh = math.fsum(total_net_demand_series)
    total_allocated_kwh = math.fsum(total_allocated_series)
    total_grid_export_kwh = math.fsum(grid_export_series)
    total_grid_import_kwh = math.fsum(total_grid_import_series)
    total_community_gen_kwh = math.fsum(community_gen)

    member_results: list[dict[str, Any]] = []
    member_alloc_totals: list[float] = []
    for i in range(n_members):
        m_alloc_total = math.fsum(allocations[i])
        member_alloc_totals.append(m_alloc_total)
        member_results.append(
            {
                "member_id": member_ids[i],
                "priority_tier": priority_tiers[i],
                "static_share": (
                    static_shares[i] if static_shares is not None else None
                ),
                "demand_kwh": demands[i],
                "generation_kwh": generations[i],
                "own_self_consumption_kwh": own_sc[i],
                "net_demand_kwh": net_demands[i],
                "member_surplus_kwh": member_surpluses[i],
                "allocated_kwh": allocations[i],
                "grid_import_kwh": grid_imports[i],
                "shared_export_kwh": shared_exports[i],
                "grid_export_kwh": member_grid_exports[i],
                "total_demand_kwh": math.fsum(demands[i]),
                "total_generation_kwh": math.fsum(generations[i]),
                "total_own_self_consumption_kwh": math.fsum(own_sc[i]),
                "total_net_demand_kwh": math.fsum(net_demands[i]),
                "total_member_surplus_kwh": math.fsum(member_surpluses[i]),
                "total_allocated_kwh": m_alloc_total,
                "total_grid_import_kwh": math.fsum(grid_imports[i]),
                "total_shared_export_kwh": math.fsum(shared_exports[i]),
                "total_grid_export_kwh": math.fsum(member_grid_exports[i]),
            }
        )

    sum_member_allocated_kwh = math.fsum(member_alloc_totals)
    pool_conserved = _isclose_scaled(
        total_allocated_kwh + total_grid_export_kwh,
        total_pool_kwh,
        scale=total_pool_kwh,
    )
    demand_conserved = _isclose_scaled(
        total_allocated_kwh + total_grid_import_kwh,
        total_net_demand_kwh,
        scale=total_net_demand_kwh,
    )
    member_sum_conserved = _isclose_scaled(
        sum_member_allocated_kwh,
        total_allocated_kwh,
        scale=total_pool_kwh + total_net_demand_kwh,
    )
    conserved = (
        timestep_balance_ok
        and pool_conserved
        and demand_conserved
        and member_sum_conserved
    )

    return {
        "key_type": key_type,
        "horizon_steps": horizon,
        "members": member_results,
        "community": {
            "community_generation_kwh": community_gen,
            "pool_kwh": pool_series,
            "total_net_demand_kwh": total_net_demand_series,
            "total_allocated_kwh": total_allocated_series,
            "grid_export_kwh": grid_export_series,
            "total_grid_import_kwh": total_grid_import_series,
            "community_shared_supply_kwh": community_shared_supply_series,
            "community_grid_export_kwh": community_grid_export_series,
            "total_community_generation_kwh": total_community_gen_kwh,
            "total_pool_kwh_sum": total_pool_kwh,
            "total_net_demand_kwh_sum": total_net_demand_kwh,
            "total_allocated_kwh_sum": total_allocated_kwh,
            "total_grid_export_kwh_sum": total_grid_export_kwh,
            "total_grid_import_kwh_sum": total_grid_import_kwh,
            "self_sufficiency_ratio": (
                total_allocated_kwh / total_net_demand_kwh
                if total_net_demand_kwh > 0.0
                else 0.0
            ),
            "pool_utilization_ratio": (
                total_allocated_kwh / total_pool_kwh if total_pool_kwh > 0.0 else 0.0
            ),
        },
        "energy_balance": {
            "conserved": conserved,
            "timestep_balance_ok": timestep_balance_ok,
            "pool_conserved": pool_conserved,
            "demand_conserved": demand_conserved,
            "member_sum_conserved": member_sum_conserved,
            "max_timestep_pool_residual_kwh": max_pool_residual,
            "max_timestep_demand_residual_kwh": max_demand_residual,
            "annual_pool_residual_kwh": abs(
                (total_allocated_kwh + total_grid_export_kwh) - total_pool_kwh
            ),
            "annual_demand_residual_kwh": abs(
                (total_allocated_kwh + total_grid_import_kwh) - total_net_demand_kwh
            ),
        },
    }


# ---------------------------------------------------------------------------
# 2. Community Bill Settlement & Individual Rationality
# ---------------------------------------------------------------------------


def settle_community_bills(payload: dict[str, Any]) -> dict[str, Any]:
    """Settle member-level standalone vs community bills and verify conservation.

    Computes standalone grid bills, internal community-sharing bills, member
    savings, Individual Rationality (``savings_i >= -1e-9`` for every member),
    and exact community surplus reconciliation via ``math.fsum`` and scaled
    ``math.isclose``.

    Args:
        payload: Dict with either a pre-computed ``allocation`` dict (from
            ``allocate_shared_energy``) or raw allocation inputs (``members``,
            optional ``community_generation_kwh``, ``key_type``), plus:
            - ``retail_import_eur_per_kwh``: scalar or length-T list [EUR/kWh].
            - ``feed_in_eur_per_kwh``: scalar or length-T list [EUR/kWh].
            - ``community_sharing_eur_per_kwh``: optional scalar or length-T
              list [EUR/kWh]; defaults to midpoint ``0.5 * (retail + feed_in)``.
            - ``local_grid_fee_discount_eur_per_kwh``: optional scalar or
              length-T list [EUR/kWh]; defaults to ``0.0``.

    Returns:
        Dict with member-level bill breakdown, community totals,
        ``individually_rational`` flag, and exact financial reconciliation.
    """
    data = _parse_payload_dict(payload, "settle_community_bills")

    if "allocation" in data and data["allocation"] is not None:
        allocation = data["allocation"]
        if (
            not isinstance(allocation, dict)
            or "members" not in allocation
            or "community" not in allocation
            or "horizon_steps" not in allocation
        ):
            raise ValueError(
                "allocation must be a valid dict returned by allocate_shared_energy"
            )
    else:
        allocation = allocate_shared_energy(data)

    horizon = _validate_non_bool_int(
        allocation["horizon_steps"], "allocation.horizon_steps", minimum=1
    )
    alloc_members: list[dict[str, Any]] = allocation["members"]
    comm_data: dict[str, Any] = allocation["community"]
    n_members = len(alloc_members)
    if n_members == 0:
        raise ValueError("allocation.members must not be empty")

    if "retail_import_eur_per_kwh" not in data:
        raise ValueError("retail_import_eur_per_kwh is required")
    if "feed_in_eur_per_kwh" not in data:
        raise ValueError("feed_in_eur_per_kwh is required")

    retail = _resolve_tariff_series(
        data["retail_import_eur_per_kwh"], "retail_import_eur_per_kwh", horizon
    )
    feed_in = _resolve_tariff_series(
        data["feed_in_eur_per_kwh"], "feed_in_eur_per_kwh", horizon
    )

    if (
        "community_sharing_eur_per_kwh" in data
        and data["community_sharing_eur_per_kwh"] is not None
    ):
        comm_price = _resolve_tariff_series(
            data["community_sharing_eur_per_kwh"],
            "community_sharing_eur_per_kwh",
            horizon,
        )
    else:
        comm_price = [0.5 * (retail[t] + feed_in[t]) for t in range(horizon)]

    if (
        "local_grid_fee_discount_eur_per_kwh" in data
        and data["local_grid_fee_discount_eur_per_kwh"] is not None
    ):
        grid_discount = _resolve_tariff_series(
            data["local_grid_fee_discount_eur_per_kwh"],
            "local_grid_fee_discount_eur_per_kwh",
            horizon,
        )
    else:
        grid_discount = [0.0] * horizon

    total_alloc_series: list[float] = comm_data["total_allocated_kwh"]
    comm_shared_supply: list[float] = comm_data["community_shared_supply_kwh"]

    # Determine attribution weights for shared community asset incremental margin
    s_floats: list[float] = []
    for m in alloc_members:
        raw_s = m.get("static_share")
        if isinstance(raw_s, bool) or not isinstance(raw_s, (int, float)):
            s_floats = []
            break
        s_floats.append(float(raw_s))
    static_weights: list[float] | None = None
    if len(s_floats) == n_members:
        s_sum = math.fsum(s_floats)
        if s_sum > 0.0 and math.isclose(s_sum, 1.0, rel_tol=_REL_TOL, abs_tol=1e-9):
            static_weights = [s / s_sum for s in s_floats]

    # Pre-extract per-member series for tight settlement loops
    net_dem_list: list[list[float]] = [m["net_demand_kwh"] for m in alloc_members]
    surplus_list: list[list[float]] = [m["member_surplus_kwh"] for m in alloc_members]
    alloc_list: list[list[float]] = [m["allocated_kwh"] for m in alloc_members]
    grid_imp_list: list[list[float]] = [m["grid_import_kwh"] for m in alloc_members]
    shared_exp_list: list[list[float]] = [m["shared_export_kwh"] for m in alloc_members]
    grid_exp_list: list[list[float]] = [m["grid_export_kwh"] for m in alloc_members]

    member_standalone_terms: list[list[float]] = [
        [0.0] * horizon for _ in range(n_members)
    ]
    member_community_terms: list[list[float]] = [
        [0.0] * horizon for _ in range(n_members)
    ]
    member_savings_terms: list[list[float]] = [
        [0.0] * horizon for _ in range(n_members)
    ]
    member_dividend_terms: list[list[float]] = [
        [0.0] * horizon for _ in range(n_members)
    ]
    community_surplus_terms: list[float] = [0.0] * horizon

    for t in range(horizon):
        p_ret = retail[t]
        p_fit = feed_in[t]
        p_com = comm_price[t]
        p_disc = grid_discount[t]
        buyer_eff_price = p_com - p_disc

        tot_alloc_t = total_alloc_series[t]
        comm_supply_t = comm_shared_supply[t]
        comm_asset_margin_t = comm_supply_t * (p_com - p_fit)

        community_surplus_terms[t] = tot_alloc_t * (p_ret - p_fit + p_disc)

        for i in range(n_members):
            nd_val = net_dem_list[i][t]
            sur_val = surplus_list[i][t]
            al_val = alloc_list[i][t]
            imp_val = grid_imp_list[i][t]
            sexp_val = shared_exp_list[i][t]
            gexp_val = grid_exp_list[i][t]

            if comm_asset_margin_t == 0.0:
                div_val = 0.0
            elif static_weights is not None:
                div_val = static_weights[i] * comm_asset_margin_t
            elif tot_alloc_t > 0.0:
                div_val = (al_val / tot_alloc_t) * comm_asset_margin_t
            else:
                div_val = 0.0

            standalone_t = nd_val * p_ret - sur_val * p_fit
            community_t = (
                imp_val * p_ret
                + al_val * buyer_eff_price
                - sexp_val * p_com
                - gexp_val * p_fit
                - div_val
            )
            savings_t = (
                al_val * (p_ret - buyer_eff_price)
                + sexp_val * (p_com - p_fit)
                + div_val
            )

            member_standalone_terms[i][t] = standalone_t
            member_community_terms[i][t] = community_t
            member_savings_terms[i][t] = savings_t
            member_dividend_terms[i][t] = div_val

    settled_members: list[dict[str, Any]] = []
    standalone_bills: list[float] = []
    community_bills: list[float] = []
    member_savings: list[float] = []
    member_dividends: list[float] = []
    bill_diff_consistent = True

    for i in range(n_members):
        m_info = alloc_members[i]
        s_bill = math.fsum(member_standalone_terms[i])
        c_bill = math.fsum(member_community_terms[i])
        sav = math.fsum(member_savings_terms[i])
        div_total = math.fsum(member_dividend_terms[i])

        if not _isclose_scaled(
            s_bill - c_bill, sav, scale=max(abs(s_bill), abs(c_bill), abs(sav))
        ):
            bill_diff_consistent = False

        alloc_kwh = float(m_info["total_allocated_kwh"])
        shared_exp_kwh = float(m_info["total_shared_export_kwh"])
        demand_kwh = float(m_info["total_demand_kwh"])
        participated_kwh = alloc_kwh + shared_exp_kwh
        denom_kwh = participated_kwh if participated_kwh > 0.0 else demand_kwh
        savings_per_kwh = (sav / denom_kwh) if denom_kwh > 0.0 else 0.0

        standalone_bills.append(s_bill)
        community_bills.append(c_bill)
        member_savings.append(sav)
        member_dividends.append(div_total)

        settled_members.append(
            {
                "member_id": m_info["member_id"],
                "standalone_bill_eur": s_bill,
                "community_bill_eur": c_bill,
                "savings_eur": sav,
                "community_asset_dividend_eur": div_total,
                "allocated_kwh": alloc_kwh,
                "shared_export_kwh": shared_exp_kwh,
                "participated_shared_kwh": participated_kwh,
                "demand_kwh": demand_kwh,
                "savings_per_kwh_eur": savings_per_kwh,
                "individually_rational": sav >= -1e-9,
            }
        )

    total_standalone_bill = math.fsum(standalone_bills)
    total_community_bill = math.fsum(community_bills)
    sum_member_savings = math.fsum(member_savings)
    total_community_savings = math.fsum(community_surplus_terms)
    total_asset_dividends = math.fsum(member_dividends)

    scale = max(
        abs(total_standalone_bill),
        abs(total_community_bill),
        abs(total_community_savings),
        abs(sum_member_savings),
    )
    savings_conserved = _isclose_scaled(
        sum_member_savings, total_community_savings, scale=scale
    )
    bill_delta_conserved = _isclose_scaled(
        total_standalone_bill - total_community_bill,
        total_community_savings,
        scale=scale,
    )
    conserved = bill_diff_consistent and savings_conserved and bill_delta_conserved
    individually_rational = all(sav >= -1e-9 for sav in member_savings)

    return {
        "key_type": allocation["key_type"],
        "horizon_steps": horizon,
        "members": settled_members,
        "total_standalone_bill_eur": total_standalone_bill,
        "total_community_bill_eur": total_community_bill,
        "sum_member_savings_eur": sum_member_savings,
        "total_community_savings_eur": total_community_savings,
        "total_community_asset_dividend_eur": total_asset_dividends,
        "individually_rational": individually_rational,
        "reconciliation": {
            "conserved": conserved,
            "savings_conserved": savings_conserved,
            "bill_delta_conserved": bill_delta_conserved,
            "member_bill_diff_consistent": bill_diff_consistent,
            "savings_residual_eur": abs(sum_member_savings - total_community_savings),
        },
    }


# ---------------------------------------------------------------------------
# 3. Cooperative Game-Theory Shapley Value Allocation
# ---------------------------------------------------------------------------


def _evaluate_coalition_surplus(
    pool: list[float],
    demand: list[float],
    weights: list[float],
) -> float:
    """Compute v(S) = fsum(min(pool[t], demand[t]) * weights[t])."""
    return math.fsum(
        (p if p <= d else d) * w for p, d, w in zip(pool, demand, weights, strict=True)
    )


def _compute_exact_shapley(
    member_ids: list[str],
    member_pool: list[list[float]],
    member_dem: list[list[float]],
    active_weights: list[float],
) -> tuple[list[float], float, list[float], bool, float, list[str] | None]:
    """Compute exact O(N * 2^N) Shapley values and verify core stability."""
    n = len(member_ids)
    n_active = len(active_weights)
    n_masks = 1 << n
    coalition_values: list[float] = [0.0] * n_masks

    # Addition-only DFS over subsets avoids floating-point subtraction drift
    # and keeps memory bounded to O(N * T_active).
    def _dfs(
        idx: int,
        mask: int,
        cur_pool: list[float],
        cur_dem: list[float],
    ) -> None:
        if idx == n:
            if mask != 0:
                coalition_values[mask] = _evaluate_coalition_surplus(
                    cur_pool, cur_dem, active_weights
                )
            return

        _dfs(idx + 1, mask, cur_pool, cur_dem)

        m_p = member_pool[idx]
        m_d = member_dem[idx]
        next_pool = [cur_pool[k] + m_p[k] for k in range(n_active)]
        next_dem = [cur_dem[k] + m_d[k] for k in range(n_active)]
        _dfs(idx + 1, mask | (1 << idx), next_pool, next_dem)

    if n_active > 0:
        _dfs(0, 0, [0.0] * n_active, [0.0] * n_active)

    factorials = [math.factorial(k) for k in range(n + 1)]
    n_fact = factorials[n]
    size_weights = [(factorials[s] * factorials[n - s - 1]) / n_fact for s in range(n)]

    phi: list[float] = [0.0] * n
    for i in range(n):
        bit_i = 1 << i
        terms: list[float] = []
        for mask in range(n_masks):
            if mask & bit_i:
                continue
            s_size = mask.bit_count()
            marginal = coalition_values[mask | bit_i] - coalition_values[mask]
            terms.append(size_weights[s_size] * marginal)
        phi[i] = math.fsum(terms)

    grand_value = coalition_values[n_masks - 1]
    standalone_values = [coalition_values[1 << i] for i in range(n)]

    # Core stability check across all non-empty coalitions S subset N
    tol = _REL_TOL * max(1.0, abs(grand_value))
    max_violation = 0.0
    blocking_mask: int | None = None
    for mask in range(1, n_masks):
        payoff = math.fsum(phi[i] for i in range(n) if mask & (1 << i))
        violation = coalition_values[mask] - payoff
        if violation > max_violation:
            max_violation = violation
            blocking_mask = mask

    if max_violation <= tol:
        core_stable = True
        reported_violation = 0.0
        most_blocking: list[str] | None = None
    else:
        core_stable = False
        reported_violation = max_violation
        assert blocking_mask is not None
        most_blocking = [member_ids[i] for i in range(n) if blocking_mask & (1 << i)]

    return (
        phi,
        grand_value,
        standalone_values,
        core_stable,
        reported_violation,
        most_blocking,
    )


def _compute_monte_carlo_shapley(
    member_pool: list[list[float]],
    member_dem: list[list[float]],
    active_weights: list[float],
    *,
    seed: int,
    samples: int,
) -> tuple[list[float], float, list[float]]:
    """Compute deterministic seeded Monte-Carlo permutation Shapley values."""
    n = len(member_pool)
    n_active = len(active_weights)
    rng = random.Random(seed)
    order = list(range(n))

    grand_pool = [
        math.fsum(member_pool[i][k] for i in range(n)) for k in range(n_active)
    ]
    grand_dem = [math.fsum(member_dem[i][k] for i in range(n)) for k in range(n_active)]
    grand_value = (
        _evaluate_coalition_surplus(grand_pool, grand_dem, active_weights)
        if n_active > 0
        else 0.0
    )
    standalone_values = [
        (
            _evaluate_coalition_surplus(member_pool[i], member_dem[i], active_weights)
            if n_active > 0
            else 0.0
        )
        for i in range(n)
    ]

    if n_active == 0 or grand_value == 0.0:
        return [0.0] * n, grand_value, standalone_values

    marginals: list[list[float]] = [[] for _ in range(n)]
    for _ in range(samples):
        rng.shuffle(order)
        cur_pool = [0.0] * n_active
        cur_dem = [0.0] * n_active
        prev_val = 0.0
        for member_idx in order:
            m_p = member_pool[member_idx]
            m_d = member_dem[member_idx]
            for k in range(n_active):
                cur_pool[k] += m_p[k]
                cur_dem[k] += m_d[k]
            next_val = _evaluate_coalition_surplus(cur_pool, cur_dem, active_weights)
            marginals[member_idx].append(next_val - prev_val)
            prev_val = next_val

    phi = [math.fsum(marginals[i]) / samples for i in range(n)]
    return phi, grand_value, standalone_values


def compute_shapley_allocation(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute cooperative game-theory Shapley surplus allocation for a community.

    Coalition value function:
    ``v(S) = sum_t min(pool_S[t], net_dem_S[t]) * max(0, retail[t] - feed_in[t] + grid_discount[t])``.

    Uses exact O(N * 2^N) enumeration for ``len(members) <= 12`` (including
    full core-stability verification over all non-empty coalitions) and
    deterministic seeded Monte-Carlo permutation Shapley for ``len(members) > 12``.

    Args:
        payload: Dict with ``members``, optional ``community_generation_kwh``,
            ``retail_import_eur_per_kwh``, ``feed_in_eur_per_kwh``, optional
            ``local_grid_fee_discount_eur_per_kwh`` (default ``0.0``), optional
            ``seed`` / ``shapley_seed`` (default ``42``), and optional
            ``samples`` / ``shapley_samples`` (default ``2000``).

    Returns:
        Dict with per-member Shapley values, grand coalition surplus ``v(N)``,
        computation metadata, and axiom verification flags (Efficiency,
        Individual Rationality, Core Stability).
    """
    data = _parse_payload_dict(payload, "compute_shapley_allocation")
    (
        member_ids,
        demands,
        generations,
        static_shares,
        _priority_tiers,
        community_gen,
        horizon,
    ) = _parse_members_and_profiles(data, require_static_shares=False)

    if "retail_import_eur_per_kwh" not in data:
        raise ValueError("retail_import_eur_per_kwh is required")
    if "feed_in_eur_per_kwh" not in data:
        raise ValueError("feed_in_eur_per_kwh is required")

    retail = _resolve_tariff_series(
        data["retail_import_eur_per_kwh"], "retail_import_eur_per_kwh", horizon
    )
    feed_in = _resolve_tariff_series(
        data["feed_in_eur_per_kwh"], "feed_in_eur_per_kwh", horizon
    )
    if (
        "local_grid_fee_discount_eur_per_kwh" in data
        and data["local_grid_fee_discount_eur_per_kwh"] is not None
    ):
        grid_discount = _resolve_tariff_series(
            data["local_grid_fee_discount_eur_per_kwh"],
            "local_grid_fee_discount_eur_per_kwh",
            horizon,
        )
    else:
        grid_discount = [0.0] * horizon

    raw_seed = data.get("shapley_seed", data.get("seed", _DEFAULT_SHAPLEY_SEED))
    seed = _validate_non_bool_int(raw_seed, "seed", minimum=0)

    raw_samples = data.get(
        "shapley_samples", data.get("samples", _DEFAULT_SHAPLEY_SAMPLES)
    )
    samples = _validate_non_bool_int(raw_samples, "samples", minimum=1)

    n_members = len(member_ids)
    _own_sc, net_demands, member_surpluses = _compute_net_profiles(
        demands, generations, horizon
    )

    # Co-ownership weights for any shared community asset so v(S) is additive
    # in pool_S and superadditive across disjoint coalitions.
    if static_shares is not None:
        share_sum = math.fsum(static_shares)
        comm_weights = [s / share_sum for s in static_shares]
    else:
        comm_weights = [1.0 / n_members] * n_members

    # Filter to active timesteps with positive spread, pool, and net demand
    active_indices: list[int] = []
    active_weights: list[float] = []
    for t in range(horizon):
        spread_t = max(0.0, retail[t] - feed_in[t] + grid_discount[t])
        if spread_t <= 0.0:
            continue
        tot_pool_t = community_gen[t] + math.fsum(
            member_surpluses[i][t] for i in range(n_members)
        )
        tot_dem_t = math.fsum(net_demands[i][t] for i in range(n_members))
        if tot_pool_t > 0.0 and tot_dem_t > 0.0:
            active_indices.append(t)
            active_weights.append(spread_t)

    member_pool_active: list[list[float]] = []
    member_dem_active: list[list[float]] = []
    for i in range(n_members):
        w_comm = comm_weights[i]
        m_sur = member_surpluses[i]
        m_dem = net_demands[i]
        member_pool_active.append(
            [m_sur[t] + w_comm * community_gen[t] for t in active_indices]
        )
        member_dem_active.append([m_dem[t] for t in active_indices])

    core_stable: bool | None
    max_core_violation: float | None
    most_blocking: list[str] | None
    method: Literal["exact", "monte_carlo"]

    if n_members <= _EXACT_SHAPLEY_MAX_MEMBERS:
        method = "exact"
        (
            phi,
            grand_value,
            standalone_values,
            core_stable,
            max_core_violation,
            most_blocking,
        ) = _compute_exact_shapley(
            member_ids, member_pool_active, member_dem_active, active_weights
        )
    else:
        method = "monte_carlo"
        phi, grand_value, standalone_values = _compute_monte_carlo_shapley(
            member_pool_active,
            member_dem_active,
            active_weights,
            seed=seed,
            samples=samples,
        )
        core_stable = None
        max_core_violation = None
        most_blocking = None

    sum_phi = math.fsum(phi)
    efficiency_satisfied = _isclose_scaled(sum_phi, grand_value, scale=grand_value)
    tol_ir = _REL_TOL * max(1.0, abs(grand_value))
    individually_rational = all(
        phi[i] >= -tol_ir and phi[i] >= standalone_values[i] - tol_ir
        for i in range(n_members)
    )

    shapley_by_member: dict[str, float] = {
        member_ids[i]: phi[i] for i in range(n_members)
    }
    member_rows = [
        {
            "member_id": member_ids[i],
            "shapley_value_eur": phi[i],
            "standalone_coalition_value_eur": standalone_values[i],
            "shapley_share": (phi[i] / grand_value) if grand_value > 0.0 else 0.0,
        }
        for i in range(n_members)
    ]

    return {
        "method": method,
        "member_count": n_members,
        "seed": seed if method == "monte_carlo" else None,
        "samples": samples if method == "monte_carlo" else None,
        "grand_coalition_surplus_eur": grand_value,
        "sum_shapley_values_eur": sum_phi,
        "shapley_values_eur": shapley_by_member,
        "members": member_rows,
        "axioms": {
            "efficiency_satisfied": efficiency_satisfied,
            "efficiency_residual_eur": abs(sum_phi - grand_value),
            "individually_rational": individually_rational,
            "core_stable": core_stable,
            "max_core_violation_eur": max_core_violation,
            "most_blocking_coalition": most_blocking,
        },
    }


# ---------------------------------------------------------------------------
# 4. Fairness Metrics (Jain's Fairness Index & Gini Coefficient)
# ---------------------------------------------------------------------------


def _jains_fairness_index(values: list[float]) -> float:
    """Compute Jain's Fairness Index J = (sum x_i)^2 / (n * sum x_i^2)."""
    n = len(values)
    if n == 0:
        raise ValueError("values must not be empty")
    sum_x = math.fsum(values)
    sum_x2 = math.fsum(v * v for v in values)
    if sum_x2 == 0.0:
        return 1.0
    raw = (sum_x * sum_x) / (n * sum_x2)
    return min(1.0, max(0.0, raw))


def _gini_coefficient(values: list[float]) -> float:
    """Compute Gini coefficient G in [0, 1] using exact O(n log n) sorted sum."""
    n = len(values)
    if n == 0:
        raise ValueError("values must not be empty")
    if n == 1:
        return 0.0
    sorted_vals = sorted(values)
    denom = math.fsum(abs(v) for v in sorted_vals)
    if denom == 0.0:
        return 0.0
    numerator = math.fsum(
        (2 * (idx + 1) - n - 1) * val for idx, val in enumerate(sorted_vals)
    )
    raw = numerator / (n * denom)
    return min(1.0, max(0.0, raw))


def compute_fairness_metrics(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute Jain's Fairness Index and Gini coefficient across community members.

    Evaluates distributional fairness over both absolute member savings (EUR)
    and normalized savings-per-kWh (EUR/kWh).

    Args:
        payload: Dict providing either:
            - ``members``: sequence of dicts containing ``savings_eur`` and
              optional ``savings_per_kwh_eur``, ``participated_shared_kwh``,
              ``allocated_kwh``, ``energy_kwh``, or ``demand_kwh``; OR
            - ``savings_eur``: sequence of finite floats, with optional
              ``savings_per_kwh_eur`` or ``energy_kwh`` / ``allocated_kwh`` /
              ``demand_kwh`` of equal length.

    Returns:
        Dict containing ``jain_index_savings``, ``gini_savings``,
        ``jain_index_savings_per_kwh``, ``gini_savings_per_kwh``, and summary
        statistics.
    """
    data = _parse_payload_dict(payload, "compute_fairness_metrics")

    savings: list[float] = []
    savings_per_kwh: list[float] | None = None

    if "members" in data and data["members"] is not None:
        raw_members = data["members"]
        if isinstance(raw_members, (str, bytes)) or not isinstance(
            raw_members, Sequence
        ):
            raise ValueError("members must be a non-empty sequence of dicts")
        if len(raw_members) == 0:
            raise ValueError("members must not be empty")

        per_kwh_values: list[float] = []
        has_energy_basis = False

        for idx, entry in enumerate(raw_members):
            if not isinstance(entry, dict):
                raise ValueError(f"members[{idx}] must be a dict")
            if "savings_eur" not in entry:
                raise ValueError(f"members[{idx}].savings_eur is required")
            sav = _validate_finite_float(
                entry["savings_eur"],
                f"members[{idx}].savings_eur",
                allow_negative=True,
            )
            savings.append(sav)

            if (
                "savings_per_kwh_eur" in entry
                and entry["savings_per_kwh_eur"] is not None
            ):
                per_kwh_values.append(
                    _validate_finite_float(
                        entry["savings_per_kwh_eur"],
                        f"members[{idx}].savings_per_kwh_eur",
                        allow_negative=True,
                    )
                )
                has_energy_basis = True
            else:
                energy_val: float | None = None
                for key in (
                    "energy_kwh",
                    "participated_shared_kwh",
                    "allocated_kwh",
                    "demand_kwh",
                ):
                    if key in entry and entry[key] is not None:
                        energy_val = _validate_finite_float(
                            entry[key], f"members[{idx}].{key}"
                        )
                        break
                if energy_val is not None:
                    has_energy_basis = True
                    per_kwh_values.append(
                        (sav / energy_val) if energy_val > 0.0 else 0.0
                    )
                else:
                    per_kwh_values.append(0.0)

        if has_energy_basis:
            savings_per_kwh = per_kwh_values
    elif "savings_eur" in data and data["savings_eur"] is not None:
        savings = _validate_float_series(
            data["savings_eur"], "savings_eur", allow_negative=True
        )
        n = len(savings)
        if "savings_per_kwh_eur" in data and data["savings_per_kwh_eur"] is not None:
            savings_per_kwh = _validate_float_series(
                data["savings_per_kwh_eur"],
                "savings_per_kwh_eur",
                expected_len=n,
                allow_negative=True,
            )
        else:
            for key in (
                "energy_kwh",
                "participated_shared_kwh",
                "allocated_kwh",
                "demand_kwh",
            ):
                if key in data and data[key] is not None:
                    energies = _validate_float_series(data[key], key, expected_len=n)
                    savings_per_kwh = [
                        (savings[i] / energies[i]) if energies[i] > 0.0 else 0.0
                        for i in range(n)
                    ]
                    break
    else:
        raise ValueError("compute_fairness_metrics requires 'members' or 'savings_eur'")

    jain_savings = _jains_fairness_index(savings)
    gini_savings = _gini_coefficient(savings)

    if savings_per_kwh is not None:
        jain_per_kwh: float | None = _jains_fairness_index(savings_per_kwh)
        gini_per_kwh: float | None = _gini_coefficient(savings_per_kwh)
    else:
        jain_per_kwh = None
        gini_per_kwh = None

    return {
        "member_count": len(savings),
        "total_savings_eur": math.fsum(savings),
        "jain_index_savings": jain_savings,
        "gini_savings": gini_savings,
        "jain_index_savings_per_kwh": jain_per_kwh,
        "gini_savings_per_kwh": gini_per_kwh,
        "savings_per_kwh_eur": savings_per_kwh,
    }


# ---------------------------------------------------------------------------
# 5. Unified Orchestrator
# ---------------------------------------------------------------------------


def evaluate_energy_sharing(payload: dict[str, Any]) -> dict[str, Any]:
    """Run end-to-end allocation, settlement, Shapley benchmark, and fairness audit.

    Orchestrates:
    1. ``allocate_shared_energy``
    2. ``settle_community_bills``
    3. Optional ``compute_shapley_allocation`` (enabled by default; disable with
       ``include_shapley=False``)
    4. ``compute_fairness_metrics``
    5. Consolidated conservation & axiom verification receipt.

    Args:
        payload: Dict combining allocation parameters, tariff parameters, and
            optional ``include_shapley`` (bool, default ``True``),
            ``shapley_seed`` (int, default ``42``), ``shapley_samples`` (int,
            default ``2000``).

    Returns:
        Dict with ``allocation``, ``settlement``, ``shapley``, ``fairness``,
        ``shapley_comparison``, and ``conservation_receipt``.
    """
    data = _parse_payload_dict(payload, "evaluate_energy_sharing")

    include_shapley_raw = data.get("include_shapley", True)
    if not isinstance(include_shapley_raw, bool):
        raise ValueError("include_shapley must be a bool")
    include_shapley = include_shapley_raw

    allocation = allocate_shared_energy(data)

    settlement_payload: dict[str, Any] = {
        "allocation": allocation,
        "retail_import_eur_per_kwh": data.get("retail_import_eur_per_kwh"),
        "feed_in_eur_per_kwh": data.get("feed_in_eur_per_kwh"),
    }
    if "community_sharing_eur_per_kwh" in data:
        settlement_payload["community_sharing_eur_per_kwh"] = data[
            "community_sharing_eur_per_kwh"
        ]
    if "local_grid_fee_discount_eur_per_kwh" in data:
        settlement_payload["local_grid_fee_discount_eur_per_kwh"] = data[
            "local_grid_fee_discount_eur_per_kwh"
        ]
    settlement = settle_community_bills(settlement_payload)

    fairness = compute_fairness_metrics({"members": settlement["members"]})

    shapley: dict[str, Any] | None = None
    shapley_comparison: dict[str, Any] | None = None
    if include_shapley:
        shapley = compute_shapley_allocation(data)
        phi_map: dict[str, float] = shapley["shapley_values_eur"]
        deviations: dict[str, float] = {}
        abs_devs: list[float] = []
        for m_row in settlement["members"]:
            mid = str(m_row["member_id"])
            diff = float(m_row["savings_eur"]) - phi_map[mid]
            deviations[mid] = diff
            abs_devs.append(abs(diff))
        shapley_fairness = compute_fairness_metrics(
            {
                "savings_eur": [
                    phi_map[str(m_row["member_id"])] for m_row in settlement["members"]
                ]
            }
        )
        shapley_comparison = {
            "settlement_minus_shapley_eur": deviations,
            "max_abs_deviation_eur": max(abs_devs) if abs_devs else 0.0,
            "l1_deviation_eur": math.fsum(abs_devs),
            "shapley_jain_index": shapley_fairness["jain_index_savings"],
            "shapley_gini": shapley_fairness["gini_savings"],
        }

    energy_conserved = bool(allocation["energy_balance"]["conserved"])
    financial_conserved = bool(settlement["reconciliation"]["conserved"])
    individually_rational = bool(settlement["individually_rational"])
    shapley_efficiency = (
        bool(shapley["axioms"]["efficiency_satisfied"]) if shapley is not None else None
    )
    shapley_ir = (
        bool(shapley["axioms"]["individually_rational"])
        if shapley is not None
        else None
    )
    shapley_core = shapley["axioms"]["core_stable"] if shapley is not None else None

    conservation_receipt = {
        "energy_conserved": energy_conserved,
        "financial_conserved": financial_conserved,
        "individually_rational": individually_rational,
        "shapley_efficiency_satisfied": shapley_efficiency,
        "shapley_individually_rational": shapley_ir,
        "shapley_core_stable": shapley_core,
        "all_conservation_checks_passed": (
            energy_conserved
            and financial_conserved
            and (shapley_efficiency if shapley_efficiency is not None else True)
        ),
    }

    return {
        "key_type": allocation["key_type"],
        "horizon_steps": allocation["horizon_steps"],
        "allocation": allocation,
        "settlement": settlement,
        "shapley": shapley,
        "fairness": fairness,
        "shapley_comparison": shapley_comparison,
        "conservation_receipt": conservation_receipt,
    }
