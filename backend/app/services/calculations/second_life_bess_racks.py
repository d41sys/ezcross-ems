"""Second-life EV battery BESS SOH binning, rack balancing, dispatch, and economics.

Pure stdlib-only calculation module (dict in / dict out, zero DB/network/I/O side
effects, ``math.fsum`` for all summations) modeling repurposed EV battery modules
in stationary grid-scale BESS applications (UL 1974, IEC 63330, EU Battery
Regulation 2023/1542):

1. ``synthesize_second_life_racks`` — SOH/capacity and DC internal-resistance
   binning into matched series strings vs unsorted input-order pairing.
2. ``allocate_parallel_rack_power`` — exact minimum-loss convex quadratic power
   allocation across heterogeneous parallel racks via KKT breakpoint active-set
   water-filling vs naive equal-power sharing.
3. ``optimize_second_life_dispatch`` — exact multi-period arbitrage and
   peak-shaving dispatch via exact piecewise-linear Slope Trick DP (supporting
   ``gamma == 0`` and ``gamma > 0``, negative electricity prices without
   simultaneous charge/discharge, asymmetric efficiencies, throughput
   degradation, feeder import/export caps, and fixed or free terminal SoC)
   benchmarked against a terminal-feasible naive baseline.
4. ``evaluate_second_life_economics`` — second-life LCOS, NPV, simple and
   discounted payback, cycle-to-EOL / RUL, residual salvage value, and avoided
   virgin-pack embodied carbon (EU Battery Reg 2023/1542).
5. ``analyze_second_life_bess_racks`` — integrated end-to-end pipeline coupling
   all four stages with step-by-step parallel rack power sharing.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping, Sequence
from typing import Any

# ---------------------------------------------------------------------------
# Module-level fallback constants (UL 1974 / IEC 63330 / EU Battery Reg)
# ---------------------------------------------------------------------------
_DEFAULT_MIN_SOH_THRESHOLD = 0.60
_DEFAULT_REFERENCE_CRATE = 0.5
_DEFAULT_SOC_MIN = 0.10
_DEFAULT_SOC_MAX = 0.90
_DEFAULT_CHARGE_EFFICIENCY = 0.95
_DEFAULT_DISCHARGE_EFFICIENCY = 0.95
_DEFAULT_DT_HOURS = 0.25
_DEFAULT_SELF_DISCHARGE_GAMMA = 0.0
_DEFAULT_DEGRADATION_COST_EUR_PER_KWH = 0.03
_DEFAULT_SOH_FADE_PER_EFC = 0.0001
_DEFAULT_CALENDAR_FADE_PER_YEAR = 0.015
_DEFAULT_ACQUISITION_COST_EUR_PER_KWH = 70.0
_DEFAULT_REPURPOSING_BOS_COST_EUR_PER_KWH = 80.0
_DEFAULT_ANNUAL_OM_COST_EUR_PER_KWH = 6.0
_DEFAULT_DISCOUNT_RATE = 0.06
_DEFAULT_VIRGIN_EMBODIED_CARBON_KG_PER_KWH = 85.0
_DEFAULT_REPURPOSING_CARBON_KG_PER_KWH = 12.0
_DEFAULT_RECYCLING_RECOVERY_EUR_PER_KWH = 18.0
_DEFAULT_DECOMMISSIONING_COST_EUR_PER_KWH = 8.0
_DEFAULT_FALLBACK_LIFETIME_YEARS = 15.0

_TOL = 1e-12
_FEAS_TOL = 1e-8
_BLOCK_TARGET = 128
_BLOCK_SPLIT = 256
_RENORM_LOW = 1e-6
_RENORM_HIGH = 1e6


# ---------------------------------------------------------------------------
# Strict input validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _require_sequence(value: Any, name: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer (not bool)")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number (not bool)")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value}")
    if min_value is not None:
        if strict_min:
            if result <= min_value:
                raise ValueError(f"{name} must be > {min_value}, got {result}")
        elif result < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {result}")
    if max_value is not None:
        if strict_max:
            if result >= max_value:
                raise ValueError(f"{name} must be < {max_value}, got {result}")
        elif result > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {result}")
    return result


def _require_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


# ---------------------------------------------------------------------------
# Component 1: SOH Binning & Series-Parallel Pack Synthesis
# ---------------------------------------------------------------------------
def _parse_module(raw: Any, index: int) -> dict[str, Any]:
    item = _require_mapping(raw, f"modules[{index}]")
    module_id = (
        _require_str(item["module_id"], f"modules[{index}].module_id")
        if "module_id" in item and item["module_id"] is not None
        else f"mod_{index}"
    )
    nominal_capacity_kwh = _require_finite_float(
        item.get("nominal_capacity_kwh"),
        f"modules[{index}].nominal_capacity_kwh",
        min_value=0.0,
        strict_min=True,
    )
    soh = _require_finite_float(
        item.get("soh"),
        f"modules[{index}].soh",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    internal_resistance_ohm = _require_finite_float(
        item.get("internal_resistance_ohm"),
        f"modules[{index}].internal_resistance_ohm",
        min_value=0.0,
        strict_min=True,
    )
    nominal_voltage_v = _require_finite_float(
        item.get("nominal_voltage_v"),
        f"modules[{index}].nominal_voltage_v",
        min_value=0.0,
        strict_min=True,
    )
    cycle_count = (
        _require_finite_float(
            item["cycle_count"],
            f"modules[{index}].cycle_count",
            min_value=0.0,
        )
        if "cycle_count" in item and item["cycle_count"] is not None
        else 0.0
    )
    chemistry = (
        _require_str(item["chemistry"], f"modules[{index}].chemistry")
        if "chemistry" in item and item["chemistry"] is not None
        else "NMC"
    )
    usable_kwh = nominal_capacity_kwh * soh
    usable_ah = (1000.0 * usable_kwh) / nominal_voltage_v
    return {
        "module_id": module_id,
        "nominal_capacity_kwh": nominal_capacity_kwh,
        "soh": soh,
        "internal_resistance_ohm": internal_resistance_ohm,
        "nominal_voltage_v": nominal_voltage_v,
        "cycle_count": cycle_count,
        "chemistry": chemistry,
        "usable_capacity_kwh": usable_kwh,
        "usable_charge_ah": usable_ah,
    }


def _assemble_strings(
    ordered_modules: Sequence[dict[str, Any]],
    modules_per_string: int,
    reference_crate: float,
    prefix: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    num_strings = len(ordered_modules) // modules_per_string
    strings: list[dict[str, Any]] = []
    for s_idx in range(num_strings):
        start = s_idx * modules_per_string
        group = ordered_modules[start : start + modules_per_string]
        string_voltage_v = math.fsum(m["nominal_voltage_v"] for m in group)
        string_resistance_ohm = math.fsum(m["internal_resistance_ohm"] for m in group)
        min_charge_ah = min(m["usable_charge_ah"] for m in group)
        usable_capacity_kwh = (min_charge_ah * string_voltage_v) / 1000.0
        raw_module_kwh = math.fsum(m["usable_capacity_kwh"] for m in group)
        stranded_capacity_kwh = max(0.0, raw_module_kwh - usable_capacity_kwh)
        nominal_capacity_kwh = math.fsum(m["nominal_capacity_kwh"] for m in group)
        min_soh = min(m["soh"] for m in group)
        max_soh = max(m["soh"] for m in group)
        mean_soh = math.fsum(m["soh"] for m in group) / float(len(group))
        nominal_weighted_soh = (
            math.fsum(m["soh"] * m["nominal_capacity_kwh"] for m in group)
            / nominal_capacity_kwh
        )
        min_r = min(m["internal_resistance_ohm"] for m in group)
        max_r = max(m["internal_resistance_ohm"] for m in group)
        ref_power_kw = reference_crate * usable_capacity_kwh
        ref_current_a = (1000.0 * ref_power_kw) / string_voltage_v
        ref_ohmic_loss_kw = (
            ref_current_a * ref_current_a * string_resistance_ohm
        ) / 1000.0
        loss_coeff_per_kw = (1000.0 * string_resistance_ohm) / (
            string_voltage_v * string_voltage_v
        )
        strings.append(
            {
                "rack_id": f"{prefix}_{s_idx}",
                "module_ids": [m["module_id"] for m in group],
                "module_count": len(group),
                "nominal_capacity_kwh": nominal_capacity_kwh,
                "usable_capacity_kwh": usable_capacity_kwh,
                "usable_charge_ah": min_charge_ah,
                "raw_module_capacity_kwh": raw_module_kwh,
                "stranded_capacity_kwh": stranded_capacity_kwh,
                "nominal_voltage_v": string_voltage_v,
                "effective_resistance_ohm": string_resistance_ohm,
                "loss_coeff_per_kw": loss_coeff_per_kw,
                "min_soh": min_soh,
                "max_soh": max_soh,
                "mean_soh": mean_soh,
                "nominal_weighted_soh": nominal_weighted_soh,
                "soh_spread": max_soh - min_soh,
                "resistance_spread_ohm": max_r - min_r,
                "reference_power_kw": ref_power_kw,
                "reference_ohmic_loss_kw": ref_ohmic_loss_kw,
                "max_charge_kw": reference_crate * usable_capacity_kwh,
                "max_discharge_kw": reference_crate * usable_capacity_kwh,
            }
        )
    unassigned = list(ordered_modules[num_strings * modules_per_string :])
    return strings, unassigned


def _pack_equal_power_loss_kw(
    strings: Sequence[dict[str, Any]],
    total_power_kw: float,
) -> float:
    if not strings or total_power_kw <= 0.0:
        return 0.0
    per_string_kw = total_power_kw / float(len(strings))
    return math.fsum(
        s["loss_coeff_per_kw"] * per_string_kw * per_string_kw for s in strings
    )


def _pack_optimal_unbounded_loss_kw(
    strings: Sequence[dict[str, Any]],
    total_power_kw: float,
) -> float:
    if not strings or total_power_kw <= 0.0:
        return 0.0
    inv_c_sum = math.fsum(1.0 / s["loss_coeff_per_kw"] for s in strings)
    return (total_power_kw * total_power_kw) / inv_c_sum


def synthesize_second_life_racks(params: Mapping[str, Any]) -> dict[str, Any]:
    """Bin retired EV modules into matched series strings (UL 1974 / IEC 63330).

    Groups qualified modules into matched series strings maximizing usable
    pack capacity under the weakest-module series bottleneck
    ``Q_string = min_m(Q_m)``, ``R_string = sum_m(R_m)``, ``V_string = sum_m(V_m)``,
    and compares sorted/matched binning against unsorted input-order pairing.

    Args:
        params: Mapping with keys:
            - ``modules`` (Sequence[Mapping]): Retired EV module records with
              ``nominal_capacity_kwh`` (kWh), ``soh`` (0..1],
              ``internal_resistance_ohm`` (Ohm), ``nominal_voltage_v`` (V),
              and optional ``module_id``, ``cycle_count``, ``chemistry``.
            - ``modules_per_string`` (int): Series modules per string (>= 1).
            - ``min_soh_threshold`` (float, optional): Screening SOH floor;
              modules must be strictly above it (default 0.60, the default
              economics EOL threshold, where no service life remains).
            - ``max_resistance_ohm`` (float | None, optional): Screening DC
              internal resistance ceiling in Ohm (default None).
            - ``reference_crate`` (float, optional): Reference C-rate for
              power-rating and ohmic-loss comparison (default 0.5).

    Returns:
        Dict containing ``binned_strings``, ``unsorted_strings``,
        ``rejected_modules``, ``unassigned_modules``, capacity/resistance
        mismatch comparison metrics, and ready-to-dispatch ``racks``.
    """
    cfg = _require_mapping(params, "params")
    raw_modules = _require_sequence(cfg.get("modules"), "modules")
    if len(raw_modules) == 0:
        raise ValueError("modules must be non-empty")

    modules_per_string = _require_int(
        cfg.get("modules_per_string"), "modules_per_string", min_value=1
    )
    min_soh_threshold = _require_finite_float(
        cfg.get("min_soh_threshold", _DEFAULT_MIN_SOH_THRESHOLD),
        "min_soh_threshold",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    max_resistance_ohm: float | None = None
    if cfg.get("max_resistance_ohm") is not None:
        max_resistance_ohm = _require_finite_float(
            cfg["max_resistance_ohm"],
            "max_resistance_ohm",
            min_value=0.0,
            strict_min=True,
        )
    reference_crate = _require_finite_float(
        cfg.get("reference_crate", _DEFAULT_REFERENCE_CRATE),
        "reference_crate",
        min_value=0.0,
        strict_min=True,
    )

    parsed_modules = [_parse_module(m, idx) for idx, m in enumerate(raw_modules)]

    qualified: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for mod in parsed_modules:
        reasons: list[str] = []
        if mod["soh"] <= min_soh_threshold:
            reasons.append("below_min_soh_threshold")
        if (
            max_resistance_ohm is not None
            and mod["internal_resistance_ohm"] > max_resistance_ohm
        ):
            reasons.append("above_max_resistance_ohm")
        if reasons:
            rejected.append({**mod, "rejection_reasons": reasons})
        else:
            qualified.append(mod)

    # Series bottleneck binning. With one nominal voltage, descending usable Ah
    # is optimal (ties broken by ascending DC resistance and descending SOH).
    # With mixed voltages, string energy min(Ah) * sum(V) also depends on how
    # voltage classes mix, so keep the best of: global Ah order, Ah order within
    # each voltage class, and input order (binning never loses capacity).
    def _ah_key(m: dict[str, Any]) -> tuple[float, float, float, str]:
        return (
            -m["usable_charge_ah"],
            m["internal_resistance_ohm"],
            -m["soh"],
            m["module_id"],
        )

    candidate_orders = [
        sorted(qualified, key=_ah_key),
        sorted(qualified, key=lambda m: (-m["nominal_voltage_v"], *_ah_key(m))),
        list(qualified),
    ]
    binned_strings, binned_unassigned = _assemble_strings(
        candidate_orders[0], modules_per_string, reference_crate, prefix="rack"
    )
    best_kwh = math.fsum(s["usable_capacity_kwh"] for s in binned_strings)
    for order in candidate_orders[1:]:
        cand_strings, cand_unassigned = _assemble_strings(
            order, modules_per_string, reference_crate, prefix="rack"
        )
        cand_kwh = math.fsum(s["usable_capacity_kwh"] for s in cand_strings)
        if cand_kwh > best_kwh + _TOL * max(1.0, best_kwh):
            binned_strings, binned_unassigned = cand_strings, cand_unassigned
            best_kwh = cand_kwh
    unsorted_strings, unsorted_unassigned = _assemble_strings(
        qualified, modules_per_string, reference_crate, prefix="unsorted_rack"
    )

    binned_usable_kwh = math.fsum(s["usable_capacity_kwh"] for s in binned_strings)
    unsorted_usable_kwh = math.fsum(s["usable_capacity_kwh"] for s in unsorted_strings)
    binned_usable_ah = math.fsum(s["usable_charge_ah"] for s in binned_strings)
    unsorted_usable_ah = math.fsum(s["usable_charge_ah"] for s in unsorted_strings)
    binned_stranded_kwh = math.fsum(s["stranded_capacity_kwh"] for s in binned_strings)
    unsorted_stranded_kwh = math.fsum(
        s["stranded_capacity_kwh"] for s in unsorted_strings
    )
    unlocked_capacity_kwh = binned_usable_kwh - unsorted_usable_kwh
    unlocked_capacity_ah = binned_usable_ah - unsorted_usable_ah
    capacity_gain_pct = (
        (100.0 * unlocked_capacity_kwh / unsorted_usable_kwh)
        if unsorted_usable_kwh > 0.0
        else 0.0
    )

    num_strings = len(binned_strings)
    binned_mean_soh_spread = (
        math.fsum(s["soh_spread"] for s in binned_strings) / float(num_strings)
        if num_strings > 0
        else 0.0
    )
    unsorted_mean_soh_spread = (
        math.fsum(s["soh_spread"] for s in unsorted_strings) / float(num_strings)
        if num_strings > 0
        else 0.0
    )
    binned_mean_r_spread = (
        math.fsum(s["resistance_spread_ohm"] for s in binned_strings)
        / float(num_strings)
        if num_strings > 0
        else 0.0
    )
    unsorted_mean_r_spread = (
        math.fsum(s["resistance_spread_ohm"] for s in unsorted_strings)
        / float(num_strings)
        if num_strings > 0
        else 0.0
    )

    # Evaluate parallel ohmic loss at identical reference power (unsorted pack C-rate power)
    common_ref_power_kw = reference_crate * unsorted_usable_kwh
    unsorted_equal_loss_kw = _pack_equal_power_loss_kw(
        unsorted_strings, common_ref_power_kw
    )
    binned_equal_loss_kw = _pack_equal_power_loss_kw(
        binned_strings, common_ref_power_kw
    )
    binned_optimal_loss_kw = _pack_optimal_unbounded_loss_kw(
        binned_strings, common_ref_power_kw
    )
    unsorted_optimal_loss_kw = _pack_optimal_unbounded_loss_kw(
        unsorted_strings, common_ref_power_kw
    )

    # Effective parallel DC resistance of assembled packs: (sum(1/R_s))^-1
    binned_parallel_r_ohm = (
        1.0 / math.fsum(1.0 / s["effective_resistance_ohm"] for s in binned_strings)
        if binned_strings
        else 0.0
    )
    unsorted_parallel_r_ohm = (
        1.0 / math.fsum(1.0 / s["effective_resistance_ohm"] for s in unsorted_strings)
        if unsorted_strings
        else 0.0
    )

    return {
        "total_input_modules": len(parsed_modules),
        "qualified_module_count": len(qualified),
        "rejected_module_count": len(rejected),
        "modules_per_string": modules_per_string,
        "num_strings": num_strings,
        "unassigned_module_count": len(binned_unassigned),
        "binned_usable_capacity_kwh": binned_usable_kwh,
        "unsorted_usable_capacity_kwh": unsorted_usable_kwh,
        "unlocked_capacity_kwh": unlocked_capacity_kwh,
        "unlocked_capacity_ah": unlocked_capacity_ah,
        "capacity_gain_pct": capacity_gain_pct,
        "binned_stranded_capacity_kwh": binned_stranded_kwh,
        "unsorted_stranded_capacity_kwh": unsorted_stranded_kwh,
        "stranded_capacity_reduction_kwh": unsorted_stranded_kwh - binned_stranded_kwh,
        "binned_mean_soh_spread": binned_mean_soh_spread,
        "unsorted_mean_soh_spread": unsorted_mean_soh_spread,
        "soh_spread_reduction": unsorted_mean_soh_spread - binned_mean_soh_spread,
        "binned_mean_resistance_spread_ohm": binned_mean_r_spread,
        "unsorted_mean_resistance_spread_ohm": unsorted_mean_r_spread,
        "resistance_spread_reduction_ohm": unsorted_mean_r_spread
        - binned_mean_r_spread,
        "binned_parallel_resistance_ohm": binned_parallel_r_ohm,
        "unsorted_parallel_resistance_ohm": unsorted_parallel_r_ohm,
        "reference_power_kw": common_ref_power_kw,
        "unsorted_equal_sharing_loss_kw": unsorted_equal_loss_kw,
        "binned_equal_sharing_loss_kw": binned_equal_loss_kw,
        "unsorted_optimal_sharing_loss_kw": unsorted_optimal_loss_kw,
        "binned_optimal_sharing_loss_kw": binned_optimal_loss_kw,
        "mismatch_loss_reduction_kw": unsorted_equal_loss_kw - binned_optimal_loss_kw,
        "binned_strings": binned_strings,
        "unsorted_strings": unsorted_strings,
        "racks": binned_strings,
        "rejected_modules": rejected,
        "unassigned_modules": binned_unassigned,
        "unsorted_unassigned_modules": unsorted_unassigned,
    }


# ---------------------------------------------------------------------------
# Component 2: Exact Minimum-Loss Heterogeneous Parallel-Rack Current Sharing
# ---------------------------------------------------------------------------
def _solve_bounded_quadratic_allocation(
    coeffs: Sequence[float],
    lowers: Sequence[float],
    uppers: Sequence[float],
    target_total: float,
) -> tuple[list[float], float, dict[str, float]]:
    """Solve min sum_r c_r * x_r^2 s.t. sum_r x_r = target_total, l_r <= x_r <= u_r.

    Exact O(R log R) KKT piecewise-linear breakpoint solver.
    Returns ``(x_opt, lambda_dual, kkt_diagnostics)``.
    """
    n = len(coeffs)
    l_sum = math.fsum(lowers)
    u_sum = math.fsum(uppers)

    if target_total < l_sum - _FEAS_TOL or target_total > u_sum + _FEAS_TOL:
        raise ValueError(
            f"Requested power {target_total} kW is outside feasible pack range "
            f"[{l_sum}, {u_sum}] kW"
        )

    if target_total <= l_sum + _TOL:
        x_opt = list(lowers)
        mu_star = min(coeffs[i] * lowers[i] for i in range(n))
    elif target_total >= u_sum - _TOL:
        x_opt = list(uppers)
        mu_star = max(coeffs[i] * uppers[i] for i in range(n))
    else:
        bp_set: set[float] = set()
        for i in range(n):
            bp_set.add(coeffs[i] * lowers[i])
            bp_set.add(coeffs[i] * uppers[i])
        bps = sorted(bp_set)

        def eval_sum(mu: float) -> float:
            vals: list[float] = []
            for idx in range(n):
                raw_x = mu / coeffs[idx]
                if raw_x <= lowers[idx]:
                    vals.append(lowers[idx])
                elif raw_x >= uppers[idx]:
                    vals.append(uppers[idx])
                else:
                    vals.append(raw_x)
            return math.fsum(vals)

        lo_idx = 0
        hi_idx = len(bps) - 1
        while hi_idx - lo_idx > 1:
            mid_idx = (lo_idx + hi_idx) // 2
            if eval_sum(bps[mid_idx]) <= target_total:
                lo_idx = mid_idx
            else:
                hi_idx = mid_idx

        mu_lo = bps[lo_idx]
        mu_hi = bps[hi_idx]
        s_lo = eval_sum(mu_lo)
        s_hi = eval_sum(mu_hi)

        if abs(s_lo - target_total) <= _TOL:
            mu_star = mu_lo
            x_opt = [
                min(uppers[i], max(lowers[i], mu_star / coeffs[i])) for i in range(n)
            ]
        elif abs(s_hi - target_total) <= _TOL:
            mu_star = mu_hi
            x_opt = [
                min(uppers[i], max(lowers[i], mu_star / coeffs[i])) for i in range(n)
            ]
        else:
            mu_mid = 0.5 * (mu_lo + mu_hi)
            fixed_terms: list[float] = []
            inv_c_terms: list[float] = []
            status: list[int] = [0] * n  # -1=lower, 0=free, +1=upper
            for i in range(n):
                if uppers[i] <= lowers[i] or coeffs[i] * uppers[i] <= mu_mid:
                    if coeffs[i] * uppers[i] <= mu_mid:
                        status[i] = 1
                        fixed_terms.append(uppers[i])
                    else:
                        status[i] = -1
                        fixed_terms.append(lowers[i])
                elif coeffs[i] * lowers[i] >= mu_mid:
                    status[i] = -1
                    fixed_terms.append(lowers[i])
                else:
                    status[i] = 0
                    inv_c_terms.append(1.0 / coeffs[i])

            inv_c_sum = math.fsum(inv_c_terms)
            fixed_sum = math.fsum(fixed_terms)
            if inv_c_sum > 0.0:
                mu_star = (target_total - fixed_sum) / inv_c_sum
                if mu_star < mu_lo:
                    mu_star = mu_lo
                elif mu_star > mu_hi:
                    mu_star = mu_hi
            else:
                mu_star = mu_mid

            x_opt = [0.0] * n
            for i in range(n):
                if status[i] == 1:
                    x_opt[i] = uppers[i]
                elif status[i] == -1:
                    x_opt[i] = lowers[i]
                else:
                    x_opt[i] = min(uppers[i], max(lowers[i], mu_star / coeffs[i]))

            # Single refinement polish for floating-point machine accuracy
            if inv_c_sum > 0.0:
                err = target_total - math.fsum(x_opt)
                mu_refined = mu_star + err / inv_c_sum
                if mu_lo - _TOL <= mu_refined <= mu_hi + _TOL:
                    mu_star = mu_refined
                    for i in range(n):
                        if status[i] == 0:
                            x_opt[i] = min(
                                uppers[i], max(lowers[i], mu_star / coeffs[i])
                            )

    lam = 2.0 * mu_star
    primal_eq_res = abs(math.fsum(x_opt) - target_total)
    bound_res = 0.0
    stat_res = 0.0
    comp_res = 0.0
    for i in range(n):
        xi = x_opt[i]
        grad = 2.0 * coeffs[i] * xi
        alpha_i = max(0.0, grad - lam)
        beta_i = max(0.0, lam - grad)
        bound_res = max(bound_res, max(0.0, lowers[i] - xi), max(0.0, xi - uppers[i]))
        stat_res = max(stat_res, abs(grad - lam - alpha_i + beta_i))
        comp_res = max(
            comp_res,
            abs(alpha_i * (xi - lowers[i])),
            abs(beta_i * (uppers[i] - xi)),
        )

    kkt_diag = {
        "primal_equality_residual": primal_eq_res,
        "bound_residual": bound_res,
        "stationarity_residual": stat_res,
        "complementarity_residual": comp_res,
        "kkt_max_residual": max(primal_eq_res, bound_res, stat_res, comp_res),
    }
    return x_opt, lam, kkt_diag


def _parse_rack(raw: Any, index: int) -> dict[str, Any]:
    item = _require_mapping(raw, f"racks[{index}]")
    rack_id = (
        _require_str(item["rack_id"], f"racks[{index}].rack_id")
        if "rack_id" in item and item["rack_id"] is not None
        else f"rack_{index}"
    )
    usable_capacity_kwh = _require_finite_float(
        item.get("usable_capacity_kwh"),
        f"racks[{index}].usable_capacity_kwh",
        min_value=0.0,
        strict_min=True,
    )
    soc = _require_finite_float(
        item.get("soc", 0.5),
        f"racks[{index}].soc",
        min_value=0.0,
        max_value=1.0,
    )
    soc_min = _require_finite_float(
        item.get("soc_min", _DEFAULT_SOC_MIN),
        f"racks[{index}].soc_min",
        min_value=0.0,
        max_value=1.0,
    )
    soc_max = _require_finite_float(
        item.get("soc_max", _DEFAULT_SOC_MAX),
        f"racks[{index}].soc_max",
        min_value=0.0,
        max_value=1.0,
    )
    if soc_min > soc_max:
        raise ValueError(
            f"racks[{index}].soc_min ({soc_min}) must be <= soc_max ({soc_max})"
        )
    effective_resistance_ohm = _require_finite_float(
        item.get("effective_resistance_ohm"),
        f"racks[{index}].effective_resistance_ohm",
        min_value=0.0,
        strict_min=True,
    )
    nominal_voltage_v = _require_finite_float(
        item.get("nominal_voltage_v"),
        f"racks[{index}].nominal_voltage_v",
        min_value=0.0,
        strict_min=True,
    )
    max_discharge_kw = _require_finite_float(
        item.get("max_discharge_kw"),
        f"racks[{index}].max_discharge_kw",
        min_value=0.0,
    )
    max_charge_kw = _require_finite_float(
        item.get("max_charge_kw"),
        f"racks[{index}].max_charge_kw",
        min_value=0.0,
    )
    charge_efficiency = _require_finite_float(
        item.get("charge_efficiency", _DEFAULT_CHARGE_EFFICIENCY),
        f"racks[{index}].charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    discharge_efficiency = _require_finite_float(
        item.get("discharge_efficiency", _DEFAULT_DISCHARGE_EFFICIENCY),
        f"racks[{index}].discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    loss_coeff_per_kw = (1000.0 * effective_resistance_ohm) / (
        nominal_voltage_v * nominal_voltage_v
    )
    return {
        "rack_id": rack_id,
        "usable_capacity_kwh": usable_capacity_kwh,
        "soc": soc,
        "soc_min": soc_min,
        "soc_max": soc_max,
        "effective_resistance_ohm": effective_resistance_ohm,
        "nominal_voltage_v": nominal_voltage_v,
        "max_discharge_kw": max_discharge_kw,
        "max_charge_kw": max_charge_kw,
        "charge_efficiency": charge_efficiency,
        "discharge_efficiency": discharge_efficiency,
        "loss_coeff_per_kw": loss_coeff_per_kw,
    }


def allocate_parallel_rack_power(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute exact minimum-loss power sharing across heterogeneous parallel racks.

    Solves the bounded convex quadratic program:
        min  sum_r c_r * P_r^2,   c_r = 1000 * R_eff,r / V_r^2
        s.t. sum_r P_r = P_req,   l_r <= P_r <= u_r
    where ``P_r > 0`` is discharge (kW) and ``P_r < 0`` is charge (kW), and
    bounds ``[l_r, u_r]`` incorporate both inverter power ratings and per-rack
    SoC energy headroom over ``dt_hours``. Compares against naive equal-power
    sharing with BMS bound clipping.

    Args:
        params: Mapping with keys:
            - ``racks`` (Sequence[Mapping]): Parallel rack definitions.
            - ``requested_power_kw`` (float): Pack power setpoint in kW
              (> 0 discharging, < 0 charging).
            - ``dt_hours`` (float, optional): Step duration in hours (default 0.25).
            - ``allow_curtailment`` (bool, optional): If True, clamps infeasible
              ``requested_power_kw`` to pack headroom instead of raising
              ``ValueError`` (default False).

    Returns:
        Dict with optimal and naive per-rack power/current/loss/post-SoC
        schedules, KKT optimality diagnostics (``kkt_max_residual < 1e-12``),
        ohmic loss savings, and premature-cutoff metrics.
    """
    cfg = _require_mapping(params, "params")
    raw_racks = _require_sequence(cfg.get("racks"), "racks")
    if len(raw_racks) == 0:
        raise ValueError("racks must be non-empty")

    requested_power_kw = _require_finite_float(
        cfg.get("requested_power_kw"), "requested_power_kw"
    )
    dt_hours = _require_finite_float(
        cfg.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        min_value=0.0,
        strict_min=True,
    )
    allow_curtailment = _require_bool(
        cfg.get("allow_curtailment", False), "allow_curtailment"
    )

    racks = [_parse_rack(r, idx) for idx, r in enumerate(raw_racks)]
    coeffs: list[float] = []
    lowers: list[float] = []
    uppers: list[float] = []
    for r in racks:
        discharge_headroom_kw = max(
            0.0,
            (
                (r["soc"] - r["soc_min"])
                * r["usable_capacity_kwh"]
                * r["discharge_efficiency"]
            )
            / dt_hours,
        )
        charge_headroom_kw = max(
            0.0,
            ((r["soc_max"] - r["soc"]) * r["usable_capacity_kwh"])
            / (r["charge_efficiency"] * dt_hours),
        )
        u_r = min(r["max_discharge_kw"], discharge_headroom_kw)
        l_r = -min(r["max_charge_kw"], charge_headroom_kw)
        coeffs.append(r["loss_coeff_per_kw"])
        lowers.append(l_r)
        uppers.append(u_r)

    min_pack_kw = math.fsum(lowers)
    max_pack_kw = math.fsum(uppers)

    if allow_curtailment:
        delivered_power_kw = min(max_pack_kw, max(min_pack_kw, requested_power_kw))
        curtailed_power_kw = requested_power_kw - delivered_power_kw
    else:
        if (
            requested_power_kw < min_pack_kw - _FEAS_TOL
            or requested_power_kw > max_pack_kw + _FEAS_TOL
        ):
            raise ValueError(
                f"requested_power_kw ({requested_power_kw}) outside feasible pack "
                f"range [{min_pack_kw}, {max_pack_kw}] kW"
            )
        delivered_power_kw = min(max_pack_kw, max(min_pack_kw, requested_power_kw))
        curtailed_power_kw = 0.0

    opt_powers, lam_dual, kkt_diag = _solve_bounded_quadratic_allocation(
        coeffs, lowers, uppers, delivered_power_kw
    )
    naive_powers, _, _ = _solve_bounded_quadratic_allocation(
        [1.0] * len(racks), lowers, uppers, delivered_power_kw
    )

    def _next_soc(rack: dict[str, Any], p_kw: float) -> float:
        soc_val = float(rack["soc"])
        cap_val = float(rack["usable_capacity_kwh"])
        if p_kw >= 0.0:
            de = (p_kw * dt_hours) / float(rack["discharge_efficiency"])
            next_s = soc_val - de / cap_val
        else:
            de = (-p_kw * dt_hours) * float(rack["charge_efficiency"])
            next_s = soc_val + de / cap_val
        return min(1.0, max(0.0, next_s))

    opt_losses: list[float] = []
    naive_losses: list[float] = []
    allocations: list[dict[str, Any]] = []
    opt_saturated_count = 0
    naive_saturated_count = 0
    prevented_cutoff_racks: list[str] = []

    for i, r in enumerate(racks):
        p_opt = opt_powers[i]
        p_naive = naive_powers[i]
        loss_opt = coeffs[i] * p_opt * p_opt
        loss_naive = coeffs[i] * p_naive * p_naive
        opt_losses.append(loss_opt)
        naive_losses.append(loss_naive)

        opt_at_bound = (
            abs(p_opt - uppers[i]) <= 1e-9 and delivered_power_kw > _TOL
        ) or (abs(p_opt - lowers[i]) <= 1e-9 and delivered_power_kw < -_TOL)
        naive_at_bound = (
            abs(p_naive - uppers[i]) <= 1e-9 and delivered_power_kw > _TOL
        ) or (abs(p_naive - lowers[i]) <= 1e-9 and delivered_power_kw < -_TOL)
        if opt_at_bound:
            opt_saturated_count += 1
        if naive_at_bound:
            naive_saturated_count += 1
        if naive_at_bound and not opt_at_bound:
            prevented_cutoff_racks.append(r["rack_id"])

        opt_next_soc = _next_soc(r, p_opt)
        naive_next_soc = _next_soc(r, p_naive)
        allocations.append(
            {
                "rack_id": r["rack_id"],
                "lower_bound_kw": lowers[i],
                "upper_bound_kw": uppers[i],
                "loss_coeff_per_kw": coeffs[i],
                "optimal_power_kw": p_opt,
                "naive_power_kw": p_naive,
                "optimal_current_a": (1000.0 * p_opt) / r["nominal_voltage_v"],
                "naive_current_a": (1000.0 * p_naive) / r["nominal_voltage_v"],
                "optimal_ohmic_loss_kw": loss_opt,
                "naive_ohmic_loss_kw": loss_naive,
                "ohmic_loss_savings_kw": loss_naive - loss_opt,
                "optimal_next_soc": opt_next_soc,
                "naive_next_soc": naive_next_soc,
                "optimal_at_bound": opt_at_bound,
                "naive_at_bound": naive_at_bound,
            }
        )

    optimal_total_loss_kw = math.fsum(opt_losses)
    naive_total_loss_kw = math.fsum(naive_losses)
    ohmic_loss_savings_kw = naive_total_loss_kw - optimal_total_loss_kw
    ohmic_loss_savings_pct = (
        (100.0 * ohmic_loss_savings_kw / naive_total_loss_kw)
        if naive_total_loss_kw > _TOL
        else 0.0
    )

    return {
        "requested_power_kw": requested_power_kw,
        "delivered_power_kw": delivered_power_kw,
        "curtailed_power_kw": curtailed_power_kw,
        "min_feasible_power_kw": min_pack_kw,
        "max_feasible_power_kw": max_pack_kw,
        "dual_lambda_per_kw": lam_dual,
        "optimal_ohmic_loss_kw": optimal_total_loss_kw,
        "naive_ohmic_loss_kw": naive_total_loss_kw,
        "ohmic_loss_savings_kw": ohmic_loss_savings_kw,
        "ohmic_loss_savings_pct": ohmic_loss_savings_pct,
        "optimal_ohmic_loss_kwh": optimal_total_loss_kw * dt_hours,
        "naive_ohmic_loss_kwh": naive_total_loss_kw * dt_hours,
        "ohmic_loss_savings_kwh": ohmic_loss_savings_kw * dt_hours,
        "optimal_saturated_rack_count": opt_saturated_count,
        "naive_saturated_rack_count": naive_saturated_count,
        "prevented_cutoff_racks": prevented_cutoff_racks,
        **kkt_diag,
        "allocations": allocations,
    }


# ---------------------------------------------------------------------------
# Component 3: Exact Multi-Period Slope Trick DP + Degradation
# ---------------------------------------------------------------------------
class _SlopeTrickCurve:
    """Bucketed piecewise-linear convex value function with O(1) lazy scaling.

    Represents a convex piecewise-linear function ``f(x)`` on ``[left_x, right_x]``
    using sorted blocks of ``[raw_slope, raw_width]`` segments where
    ``actual_slope = raw_slope * s_scale`` and ``actual_width = raw_width * w_scale``.
    """

    __slots__ = (
        "left_x",
        "left_y",
        "w_scale",
        "s_scale",
        "blocks",
        "block_widths",
        "block_max_slopes",
        "total_raw_width",
    )

    def __init__(self, x0: float, y0: float = 0.0) -> None:
        self.left_x: float = x0
        self.left_y: float = y0
        self.w_scale: float = 1.0
        self.s_scale: float = 1.0
        self.blocks: list[list[list[float]]] = []
        self.block_widths: list[float] = []
        self.block_max_slopes: list[float] = []
        self.total_raw_width: float = 0.0

    @property
    def right_x(self) -> float:
        return self.left_x + self.total_raw_width * self.w_scale

    def renormalize(self) -> None:
        s_sc = self.s_scale
        w_sc = self.w_scale
        for bi, block in enumerate(self.blocks):
            for seg in block:
                seg[0] *= s_sc
                seg[1] *= w_sc
            self.block_widths[bi] = math.fsum(seg[1] for seg in block)
            self.block_max_slopes[bi] = block[-1][0]
        self.total_raw_width = math.fsum(self.block_widths)
        self.w_scale = 1.0
        self.s_scale = 1.0

    def scale_backward(self, alpha: float) -> None:
        """Transform W_t(y) into V_t(E) = W_t(alpha * E) (contractive on slopes)."""
        if alpha == 1.0:
            return
        self.left_x /= alpha
        self.w_scale /= alpha
        self.s_scale *= alpha

    def maybe_renormalize(self) -> None:
        if self.w_scale > _RENORM_HIGH or self.s_scale < _RENORM_LOW:
            self.renormalize()

    def prefix_width_before_slope(self, actual_slope: float) -> float:
        if not self.blocks:
            return 0.0
        actual_tol = 1e-13 * max(1.0, abs(actual_slope))
        threshold = (actual_slope - actual_tol) / self.s_scale
        bi = bisect.bisect_left(self.block_max_slopes, threshold)
        raw_terms: list[float] = list(self.block_widths[:bi])
        if bi < len(self.blocks):
            for seg in self.blocks[bi]:
                if seg[0] < threshold:
                    raw_terms.append(seg[1])
                else:
                    break
        return math.fsum(raw_terms) * self.w_scale

    def insert_segment(self, actual_slope: float, actual_width: float) -> None:
        if actual_width <= 1e-14:
            return
        raw_s = actual_slope / self.s_scale
        raw_w = actual_width / self.w_scale
        if not self.blocks:
            self.blocks.append([[raw_s, raw_w]])
            self.block_widths.append(raw_w)
            self.block_max_slopes.append(raw_s)
            self.total_raw_width = raw_w
            return

        bi = bisect.bisect_left(self.block_max_slopes, raw_s)
        if bi == len(self.blocks):
            bi -= 1
        block = self.blocks[bi]

        lo = 0
        hi = len(block)
        while lo < hi:
            mid = (lo + hi) // 2
            if block[mid][0] < raw_s:
                lo = mid + 1
            else:
                hi = mid

        actual_tol = 1e-13 * max(1.0, abs(actual_slope))
        tol = actual_tol / self.s_scale
        merged = False
        if lo < len(block) and abs(block[lo][0] - raw_s) <= tol:
            block[lo][1] += raw_w
            merged = True
        elif lo > 0 and abs(block[lo - 1][0] - raw_s) <= tol:
            block[lo - 1][1] += raw_w
            merged = True
        if not merged:
            block.insert(lo, [raw_s, raw_w])

        self.block_widths[bi] = math.fsum(seg[1] for seg in block)
        self.block_max_slopes[bi] = block[-1][0]

        if len(block) >= _BLOCK_SPLIT:
            right_half = block[_BLOCK_TARGET:]
            left_half = block[:_BLOCK_TARGET]
            self.blocks[bi] = left_half
            self.block_widths[bi] = math.fsum(seg[1] for seg in left_half)
            self.block_max_slopes[bi] = left_half[-1][0]
            self.blocks.insert(bi + 1, right_half)
            self.block_widths.insert(bi + 1, math.fsum(seg[1] for seg in right_half))
            self.block_max_slopes.insert(bi + 1, right_half[-1][0])

        self.total_raw_width = math.fsum(self.block_widths)

    def convolve(
        self,
        u_min: float,
        h_u_min: float,
        h_segments: Sequence[tuple[float, float]],
    ) -> list[float]:
        """Exact infimal convolution with convex piecewise-linear h(u).

        Returns the list of breakpoints ``X_j`` before insertion for O(1)-per-step
        optimal forward primal rollout.
        """
        x_points = [
            self.left_x + self.prefix_width_before_slope(slope)
            for _, slope in h_segments
        ]
        self.left_x += u_min
        self.left_y = math.fsum([self.left_y, h_u_min])
        for width, slope in h_segments:
            self.insert_segment(slope, width)
        return x_points

    def clip_domain(self, e_min: float, e_max: float) -> None:
        cur_right = self.right_x
        if cur_right < e_min - _FEAS_TOL or self.left_x > e_max + _FEAS_TOL:
            raise ValueError(
                f"Dispatch problem is infeasible: reachable energy "
                f"[{self.left_x}, {cur_right}] kWh does not intersect "
                f"[{e_min}, {e_max}] kWh"
            )

        if self.left_x < e_min:
            need_raw = (e_min - self.left_x) / self.w_scale
            dy_raw_terms: list[float] = []
            while self.blocks and self.block_widths[0] <= need_raw:
                popped = self.blocks.pop(0)
                popped_w = self.block_widths.pop(0)
                self.block_max_slopes.pop(0)
                for seg in popped:
                    dy_raw_terms.append(seg[0] * seg[1])
                need_raw = max(0.0, need_raw - popped_w)

            if self.blocks and need_raw > 0.0:
                block = self.blocks[0]
                drop_idx = 0
                while drop_idx < len(block) and need_raw > 0.0:
                    seg = block[drop_idx]
                    if seg[1] <= need_raw:
                        dy_raw_terms.append(seg[0] * seg[1])
                        need_raw = max(0.0, need_raw - seg[1])
                        drop_idx += 1
                    else:
                        dy_raw_terms.append(seg[0] * need_raw)
                        seg[1] -= need_raw
                        need_raw = 0.0
                if drop_idx >= len(block):
                    self.blocks.pop(0)
                    self.block_widths.pop(0)
                    self.block_max_slopes.pop(0)
                else:
                    if drop_idx > 0:
                        del block[:drop_idx]
                    self.block_widths[0] = math.fsum(seg[1] for seg in block)
                    self.block_max_slopes[0] = block[-1][0]

            self.left_y = math.fsum(
                [self.left_y, math.fsum(dy_raw_terms) * (self.w_scale * self.s_scale)]
            )
            self.left_x = e_min
            self.total_raw_width = math.fsum(self.block_widths)

        cur_right = self.right_x
        if cur_right > e_max:
            if self.left_x > e_max:
                self.left_x = e_max
            max_raw = max(0.0, (e_max - self.left_x) / self.w_scale)
            if max_raw <= 0.0:
                self.blocks.clear()
                self.block_widths.clear()
                self.block_max_slopes.clear()
                self.total_raw_width = 0.0
            elif max_raw < 0.5 * self.total_raw_width:
                # Walk from the left to prevent catastrophic cancellation in
                # (total_raw_width - max_raw) when gamma -> 1 (alpha -> 0).
                keep_raw = max_raw
                new_blocks: list[list[list[float]]] = []
                new_widths: list[float] = []
                new_max_slopes: list[float] = []
                for bi, block in enumerate(self.blocks):
                    bw = self.block_widths[bi]
                    if bw <= keep_raw:
                        new_blocks.append(block)
                        new_widths.append(bw)
                        new_max_slopes.append(self.block_max_slopes[bi])
                        keep_raw -= bw
                        if keep_raw <= 0.0:
                            break
                    else:
                        kept_block: list[list[float]] = []
                        for seg in block:
                            if seg[1] <= keep_raw:
                                kept_block.append(seg)
                                keep_raw -= seg[1]
                                if keep_raw <= 0.0:
                                    break
                            else:
                                kept_block.append([seg[0], keep_raw])
                                keep_raw = 0.0
                                break
                        if kept_block:
                            new_blocks.append(kept_block)
                            new_widths.append(math.fsum(s[1] for s in kept_block))
                            new_max_slopes.append(kept_block[-1][0])
                        break
                self.blocks = new_blocks
                self.block_widths = new_widths
                self.block_max_slopes = new_max_slopes
                self.total_raw_width = math.fsum(self.block_widths)
            else:
                excess_raw = max(0.0, self.total_raw_width - max_raw)
                while self.blocks and self.block_widths[-1] <= excess_raw:
                    self.blocks.pop()
                    popped_w = self.block_widths.pop()
                    self.block_max_slopes.pop()
                    excess_raw = max(0.0, excess_raw - popped_w)

                if self.blocks and excess_raw > 0.0:
                    block = self.blocks[-1]
                    while block and excess_raw > 0.0:
                        seg = block[-1]
                        if seg[1] <= excess_raw:
                            block.pop()
                            excess_raw = max(0.0, excess_raw - seg[1])
                        else:
                            seg[1] -= excess_raw
                            excess_raw = 0.0
                    if not block:
                        self.blocks.pop()
                        self.block_widths.pop()
                        self.block_max_slopes.pop()
                    else:
                        self.block_widths[-1] = math.fsum(seg[1] for seg in block)
                        self.block_max_slopes[-1] = block[-1][0]

                self.total_raw_width = math.fsum(self.block_widths)


def _meter_cost(
    net_grid_kw: float,
    buy_price: float,
    sell_price: float,
    dt_hours: float,
) -> float:
    if net_grid_kw >= 0.0:
        return buy_price * net_grid_kw * dt_hours
    return sell_price * net_grid_kw * dt_hours


def _step_energy_cost_no_simul(
    u_kwh: float,
    load_kw: float,
    buy_price: float,
    sell_price: float,
    eta_c: float,
    eta_d: float,
    deg_cost: float,
    dt_hours: float,
) -> float:
    if u_kwh >= 0.0:
        p_c = u_kwh / (eta_c * dt_hours)
        p_d = 0.0
    else:
        p_c = 0.0
        p_d = (-u_kwh * eta_d) / dt_hours
    net_grid = load_kw + p_c - p_d
    return math.fsum(
        [
            _meter_cost(net_grid, buy_price, sell_price, dt_hours),
            deg_cost * (p_c + p_d) * dt_hours,
        ]
    )


_PiecewiseLinear = tuple[list[float], list[float]]


def _pl_eval(xs: Sequence[float], ys: Sequence[float], x: float) -> float:
    """Evaluate a continuous piecewise-linear function, clamped to its domain."""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    k = bisect.bisect_right(xs, x) - 1
    x0 = xs[k]
    x1 = xs[k + 1]
    return ys[k] + (ys[k + 1] - ys[k]) * ((x - x0) / (x1 - x0))


def _pl_simplify(xs: list[float], ys: list[float]) -> _PiecewiseLinear:
    """Drop duplicate abscissae and collinear interior breakpoints."""
    out_x: list[float] = [xs[0]]
    out_y: list[float] = [ys[0]]
    for x, y in zip(xs[1:], ys[1:], strict=True):
        if x - out_x[-1] <= 1e-12 * max(1.0, abs(x)):
            out_y[-1] = min(out_y[-1], y)
            continue
        if len(out_x) >= 2:
            x0, y0 = out_x[-2], out_y[-2]
            x1, y1 = out_x[-1], out_y[-1]
            interp = y0 + (y - y0) * ((x1 - x0) / (x - x0))
            if abs(y1 - interp) <= 1e-12 * max(1.0, abs(y1)):
                out_x[-1] = x
                out_y[-1] = y
                continue
        out_x.append(x)
        out_y.append(y)
    return out_x, out_y


def _pl_lower_envelope(
    pieces: Sequence[_PiecewiseLinear], lo: float, hi: float
) -> _PiecewiseLinear:
    """Exact lower envelope on ``[lo, hi]`` of continuous piecewise-linear pieces."""
    grid_set = {lo, hi}
    for p_xs, _ in pieces:
        for x in p_xs:
            if lo < x < hi:
                grid_set.add(x)
    grid = sorted(grid_set)
    n_grid = len(grid)
    values: list[list[float | None]] = []
    for p_xs, p_ys in pieces:
        tol_lo = 1e-12 * max(1.0, abs(p_xs[0]))
        tol_hi = 1e-12 * max(1.0, abs(p_xs[-1]))
        row: list[float | None] = [
            _pl_eval(p_xs, p_ys, g)
            if p_xs[0] - tol_lo <= g <= p_xs[-1] + tol_hi
            else None
            for g in grid
        ]
        values.append(row)

    out_x: list[float] = []
    out_y: list[float] = []
    for k in range(n_grid):
        at_k = [row[k] for row in values if row[k] is not None]
        if at_k:
            out_x.append(grid[k])
            out_y.append(min(v for v in at_k if v is not None))
        if k == n_grid - 1:
            break
        lines = [
            (v0, v1)
            for row in values
            if (v0 := row[k]) is not None and (v1 := row[k + 1]) is not None
        ]
        crossings: list[float] = []
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                d0 = lines[i][0] - lines[j][0]
                d1 = lines[i][1] - lines[j][1]
                if d0 * d1 < 0.0:
                    crossings.append(d0 / (d0 - d1))
        width = grid[k + 1] - grid[k]
        for frac in sorted(crossings):
            out_x.append(grid[k] + frac * width)
            out_y.append(min(v0 + frac * (v1 - v0) for v0, v1 in lines))
    if not out_x:
        raise ValueError(
            "Dispatch problem is infeasible: empty value-function domain "
            f"[{lo}, {hi}] kWh"
        )
    return _pl_simplify(out_x, out_y)


def _pl_dispatch_step(
    value_next: _PiecewiseLinear,
    h_us: Sequence[float],
    h_vals: Sequence[float],
    alpha: float,
    e_lo: float,
    e_hi: float,
) -> _PiecewiseLinear:
    """Exact Bellman step for a general (possibly nonconvex) PL value function.

    Computes ``V_t(E) = min_u h(u) + V_{t+1}(alpha * E + u)`` on ``[e_lo, e_hi]``,
    where ``h`` is the continuous PL step cost with breakpoints ``(h_us, h_vals)``.
    On every linear piece of ``h`` the minimum is attained at a piece endpoint or
    where ``alpha * E + u`` sits on a local minimum of ``V_{t+1}(z) + s z``, so the
    lower envelope of those candidates is exact.
    """
    f_xs, f_ys = value_next
    f_lo = f_xs[0]
    f_hi = f_xs[-1]
    f_slopes = [
        (f_ys[i + 1] - f_ys[i]) / (f_xs[i + 1] - f_xs[i]) for i in range(len(f_xs) - 1)
    ]
    pieces: list[_PiecewiseLinear] = [
        ([x - u_k for x in f_xs], [y + h_k for y in f_ys])
        for u_k, h_k in zip(h_us, h_vals, strict=True)
    ]
    for j in range(len(h_us) - 1):
        a = h_us[j]
        b = h_us[j + 1]
        if b - a <= 1e-14:
            continue
        s = (h_vals[j + 1] - h_vals[j]) / (b - a)
        for i, (x_i, f_i) in enumerate(zip(f_xs, f_ys, strict=True)):
            left_ok = i == 0 or f_slopes[i - 1] + s <= 1e-12
            right_ok = i == len(f_xs) - 1 or f_slopes[i] + s >= -1e-12
            if (i == 0 or i == len(f_xs) - 1) or (left_ok and right_ok):
                pieces.append(
                    ([x_i - b, x_i - a], [h_vals[j + 1] + f_i, h_vals[j] + f_i])
                )

    y_lo = max(alpha * e_lo, f_lo - h_us[-1])
    y_hi = min(alpha * e_hi, f_hi - h_us[0])
    if y_lo > y_hi:
        if y_lo > y_hi + _FEAS_TOL:
            raise ValueError(
                "Dispatch problem is infeasible: reachable energy does not "
                f"intersect [{e_lo}, {e_hi}] kWh"
            )
        y_lo = y_hi = 0.5 * (y_lo + y_hi)
    w_xs, w_ys = _pl_lower_envelope(pieces, y_lo, y_hi)
    return [x / alpha for x in w_xs], w_ys


def _pl_argmin_step(
    value_next: _PiecewiseLinear,
    h_us: Sequence[float],
    h_vals: Sequence[float],
    y: float,
) -> float:
    """Return the exact minimizer ``u`` of ``h(u) + V_{t+1}(y + u)``."""
    f_xs, f_ys = value_next
    u_lo = max(h_us[0], f_xs[0] - y)
    u_hi = min(h_us[-1], f_xs[-1] - y)
    if u_lo > u_hi:
        return 0.5 * (u_lo + u_hi)
    candidates = [u_lo, u_hi]
    candidates.extend(u for u in h_us if u_lo < u < u_hi)
    candidates.extend(x - y for x in f_xs if u_lo < x - y < u_hi)
    best_u = u_lo
    best_cost = math.inf
    for u in candidates:
        cost = _pl_eval(h_us, h_vals, u) + _pl_eval(f_xs, f_ys, y + u)
        if cost < best_cost - 1e-12 * max(1.0, abs(cost)) or (
            cost <= best_cost + 1e-12 * max(1.0, abs(cost)) and abs(u) < abs(best_u)
        ):
            best_u = u
            best_cost = min(best_cost, cost)
    return best_u


def _curve_to_pl(curve: _SlopeTrickCurve) -> _PiecewiseLinear:
    xs = [curve.left_x]
    ys = [curve.left_y]
    for block in curve.blocks:
        for raw_s, raw_w in block:
            width = raw_w * curve.w_scale
            if width <= 1e-14:
                continue
            xs.append(xs[-1] + width)
            ys.append(ys[-1] + raw_s * curve.s_scale * width)
    return xs, ys


def _pl_to_curve_if_convex(value: _PiecewiseLinear) -> _SlopeTrickCurve | None:
    xs, ys = value
    slopes = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(len(xs) - 1)]
    for i in range(len(slopes) - 1):
        if slopes[i] > slopes[i + 1] + 1e-12 * max(1.0, abs(slopes[i])):
            return None
    curve = _SlopeTrickCurve(xs[0], ys[0])
    for i, slope in enumerate(slopes):
        curve.insert_segment(slope, xs[i + 1] - xs[i])
    return curve


def _build_step_transition(
    load_kw: float,
    buy_price: float,
    sell_price: float,
    p_c_max: float,
    p_d_max: float,
    eta_c: float,
    eta_d: float,
    deg_cost: float,
    dt_hours: float,
    imp_cap: float | None,
    exp_cap: float | None,
    step_idx: int,
) -> dict[str, Any]:
    """Construct exact feasible interval and piecewise-linear step cost h_t(u)."""
    p_c_lo = 0.0 if exp_cap is None else max(0.0, -exp_cap - load_kw)
    p_c_hi = p_c_max if imp_cap is None else min(p_c_max, imp_cap - load_kw)
    charge_ok = p_c_lo <= p_c_hi + _FEAS_TOL

    p_d_lo = 0.0 if imp_cap is None else max(0.0, load_kw - imp_cap)
    p_d_hi = p_d_max if exp_cap is None else min(p_d_max, load_kw + exp_cap)
    discharge_ok = p_d_lo <= p_d_hi + _FEAS_TOL

    if not charge_ok and not discharge_ok:
        raise ValueError(
            f"Dispatch infeasible at step {step_idx}: feeder caps cannot be satisfied "
            f"with load={load_kw} kW, P_c_max={p_c_max} kW, P_d_max={p_d_max} kW"
        )

    def _build_branch_segments(
        u_lo: float,
        u_hi: float,
        u_zero: float,
        s_exp: float,
        s_imp: float,
    ) -> list[tuple[float, float]]:
        segs: list[tuple[float, float]] = []
        if u_hi <= u_lo + 1e-14:
            return segs
        if u_zero <= u_lo + 1e-14:
            segs.append((u_hi - u_lo, s_imp))
        elif u_zero >= u_hi - 1e-14:
            segs.append((u_hi - u_lo, s_exp))
        else:
            segs.append((u_zero - u_lo, s_exp))
            segs.append((u_hi - u_zero, s_imp))
        return segs

    discharge_segs: list[tuple[float, float]] = []
    charge_segs: list[tuple[float, float]] = []
    u_d_min = 0.0
    u_d_max = 0.0
    u_c_min = 0.0
    u_c_max = 0.0

    if discharge_ok:
        p_d_lo_c = max(0.0, min(p_d_lo, p_d_hi))
        p_d_hi_c = max(p_d_lo_c, p_d_hi)
        u_d_min = -(p_d_hi_c * dt_hours) / eta_d
        u_d_max = -(p_d_lo_c * dt_hours) / eta_d
        u_zero_d = -(load_kw * dt_hours) / eta_d
        s_d_exp = eta_d * (sell_price - deg_cost)
        s_d_imp = eta_d * (buy_price - deg_cost)
        discharge_segs = _build_branch_segments(
            u_d_min, u_d_max, u_zero_d, s_d_exp, s_d_imp
        )

    if charge_ok:
        p_c_lo_c = max(0.0, min(p_c_lo, p_c_hi))
        p_c_hi_c = max(p_c_lo_c, p_c_hi)
        u_c_min = eta_c * p_c_lo_c * dt_hours
        u_c_max = eta_c * p_c_hi_c * dt_hours
        u_zero_c = -eta_c * load_kw * dt_hours
        s_c_exp = (sell_price + deg_cost) / eta_c
        s_c_imp = (buy_price + deg_cost) / eta_c
        charge_segs = _build_branch_segments(
            u_c_min, u_c_max, u_zero_c, s_c_exp, s_c_imp
        )

    if discharge_ok and not charge_ok:
        u_min, u_max = u_d_min, u_d_max
        h_u_min = _step_energy_cost_no_simul(
            u_min, load_kw, buy_price, sell_price, eta_c, eta_d, deg_cost, dt_hours
        )
        return {
            "u_min": u_min,
            "u_max": u_max,
            "h_u_min": h_u_min,
            "segments": discharge_segs,
            "nonconvex_deep_negative": False,
        }

    if charge_ok and not discharge_ok:
        u_min, u_max = u_c_min, u_c_max
        h_u_min = _step_energy_cost_no_simul(
            u_min, load_kw, buy_price, sell_price, eta_c, eta_d, deg_cost, dt_hours
        )
        return {
            "u_min": u_min,
            "u_max": u_max,
            "h_u_min": h_u_min,
            "segments": charge_segs,
            "nonconvex_deep_negative": False,
        }

    # Both discharge and charge branches are feasible (they meet at u = 0).
    u_min = u_d_min
    u_max = u_c_max
    combined_segs = discharge_segs + charge_segs
    is_convex = True
    for idx in range(len(combined_segs) - 1):
        if combined_segs[idx][1] > combined_segs[idx + 1][1] + 1e-12:
            is_convex = False
            break

    # Negative-price regime: charging earns more per stored kWh than discharging,
    # so h_t is concave at u = 0. The DP handles these steps exactly with a
    # general piecewise-linear value function (see ``_pl_dispatch_step``).
    h_u_min = _step_energy_cost_no_simul(
        u_min, load_kw, buy_price, sell_price, eta_c, eta_d, deg_cost, dt_hours
    )
    return {
        "u_min": u_min,
        "u_max": u_max,
        "h_u_min": h_u_min,
        "segments": combined_segs,
        "nonconvex_deep_negative": not is_convex,
    }


def _evaluate_schedule(
    u_schedule: Sequence[float],
    e0: float,
    alpha: float,
    e_cap: float,
    load_kw: Sequence[float],
    buy_prices: Sequence[float],
    sell_prices: Sequence[float],
    eta_c: float,
    eta_d: float,
    deg_cost: float,
    dt_hours: float,
) -> dict[str, Any]:
    e_curr = e0
    soc_kwh: list[float] = [e0]
    soc_frac: list[float] = [e0 / e_cap]
    charge_kw: list[float] = []
    discharge_kw: list[float] = []
    grid_imp_kw: list[float] = []
    grid_exp_kw: list[float] = []
    energy_costs: list[float] = []
    deg_costs: list[float] = []
    throughput_terms: list[float] = []
    discharged_terms: list[float] = []
    charged_terms: list[float] = []
    simul_steps = 0

    for t, u_val in enumerate(u_schedule):
        if u_val > 1e-13:
            p_c = u_val / (eta_c * dt_hours)
            p_d = 0.0
        elif u_val < -1e-13:
            p_c = 0.0
            p_d = (-u_val * eta_d) / dt_hours
        else:
            p_c = 0.0
            p_d = 0.0

        if p_c > 1e-9 and p_d > 1e-9:
            simul_steps += 1

        net_grid = load_kw[t] + p_c - p_d
        g_imp = max(0.0, net_grid)
        g_exp = max(0.0, -net_grid)
        e_cost = math.fsum(
            [buy_prices[t] * g_imp * dt_hours, -sell_prices[t] * g_exp * dt_hours]
        )
        d_cost = deg_cost * (p_c + p_d) * dt_hours

        e_curr = alpha * e_curr + (eta_c * p_c - p_d / eta_d) * dt_hours
        soc_kwh.append(e_curr)
        soc_frac.append(e_curr / e_cap)
        charge_kw.append(p_c)
        discharge_kw.append(p_d)
        grid_imp_kw.append(g_imp)
        grid_exp_kw.append(g_exp)
        energy_costs.append(e_cost)
        deg_costs.append(d_cost)
        throughput_terms.append((p_c + p_d) * dt_hours)
        discharged_terms.append(p_d * dt_hours)
        charged_terms.append(p_c * dt_hours)

    total_energy_cost = math.fsum(energy_costs)
    total_deg_cost = math.fsum(deg_costs)
    total_cost = math.fsum([total_energy_cost, total_deg_cost])
    return {
        "soc_kwh": soc_kwh,
        "soc_fraction": soc_frac,
        "charge_kw": charge_kw,
        "discharge_kw": discharge_kw,
        "grid_import_kw": grid_imp_kw,
        "grid_export_kw": grid_exp_kw,
        "energy_cost_eur": total_energy_cost,
        "degradation_cost_eur": total_deg_cost,
        "total_cost_eur": total_cost,
        "total_throughput_kwh": math.fsum(throughput_terms),
        "total_discharged_kwh": math.fsum(discharged_terms),
        "total_charged_kwh": math.fsum(charged_terms),
        "peak_import_kw": max(grid_imp_kw) if grid_imp_kw else 0.0,
        "peak_export_kw": max(grid_exp_kw) if grid_exp_kw else 0.0,
        "simultaneous_charge_discharge_steps": simul_steps,
    }


def optimize_second_life_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact multi-period BESS arbitrage and peak-shaving dispatch.

    Uses exact piecewise-linear Slope Trick dynamic programming with O(1) lazy
    self-discharge scaling on convex steps; negative-price steps, whose cost is
    nonconvex without simultaneous charge/discharge, switch to an exact general
    piecewise-linear value function until it is convex again. Supports
    ``gamma == 0`` (lossless) and ``gamma > 0`` (self-discharge), negative
    electricity prices without simultaneous charge/discharge, asymmetric
    efficiencies, throughput degradation cost, feeder import/export caps, and
    fixed, ranged, or free terminal SoC. Benchmarks against a naive baseline
    subject to the exact same backward terminal feasibility envelope.

    Args:
        params: Mapping with keys:
            - ``usable_capacity_kwh`` (float): Pack usable energy capacity (kWh).
            - ``max_charge_kw`` (float): Pack max charge power (kW, >= 0).
            - ``max_discharge_kw`` (float): Pack max discharge power (kW, >= 0).
            - ``buy_prices_eur_per_kwh`` (Sequence[float]): Grid import price
              series (EUR/kWh); negative prices allowed.
            - ``sell_prices_eur_per_kwh`` (Sequence[float], optional): Grid
              export price series (EUR/kWh, <= buy price; defaults to buy price).
            - ``load_kw`` (Sequence[float], optional): Net site load series
              (kW; positive = demand, negative = generation surplus; default 0).
            - ``dt_hours`` (float, optional): Step duration in hours (default 0.25).
            - ``soc_min`` (float, optional): Minimum SoC fraction (default 0.10).
            - ``soc_max`` (float, optional): Maximum SoC fraction (default 0.90).
            - ``initial_soc`` (float, optional): Initial SoC fraction (default 0.50).
            - ``terminal_soc_target`` (float | None, optional): Fixed terminal
              SoC equality constraint (default None).
            - ``terminal_soc_min`` (float | None, optional): Lower bound on
              terminal SoC (default None -> ``soc_min``).
            - ``terminal_soc_max`` (float | None, optional): Upper bound on
              terminal SoC (default None -> ``soc_max``).
            - ``charge_efficiency`` (float, optional): (0, 1], default 0.95.
            - ``discharge_efficiency`` (float, optional): (0, 1], default 0.95.
            - ``self_discharge_gamma`` (float, optional): Per-step retention
              loss fraction in [0, 1), default 0.0.
            - ``degradation_cost_eur_per_kwh`` (float, optional): Throughput
              degradation cost (EUR/kWh, default 0.03).
            - ``feeder_import_cap_kw`` (float | None, optional): Max grid import
              power (kW, >= 0, default None).
            - ``feeder_export_cap_kw`` (float | None, optional): Max grid export
              power (kW, >= 0, default None).
            - ``baseline_mode`` (str, optional): ``"idle_feasible"`` (default)
              or ``"self_consumption"``.

    Returns:
        Dict containing optimal and baseline costs, savings, peak import
        reduction, degradation metrics, feasibility envelope, and step-by-step
        schedules.
    """
    cfg = _require_mapping(params, "params")
    e_cap = _require_finite_float(
        cfg.get("usable_capacity_kwh"),
        "usable_capacity_kwh",
        min_value=0.0,
        strict_min=True,
    )
    p_c_max = _require_finite_float(
        cfg.get("max_charge_kw"), "max_charge_kw", min_value=0.0
    )
    p_d_max = _require_finite_float(
        cfg.get("max_discharge_kw"), "max_discharge_kw", min_value=0.0
    )
    dt_hours = _require_finite_float(
        cfg.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        min_value=0.0,
        strict_min=True,
    )
    soc_min = _require_finite_float(
        cfg.get("soc_min", _DEFAULT_SOC_MIN),
        "soc_min",
        min_value=0.0,
        max_value=1.0,
    )
    soc_max = _require_finite_float(
        cfg.get("soc_max", _DEFAULT_SOC_MAX),
        "soc_max",
        min_value=0.0,
        max_value=1.0,
    )
    if soc_min > soc_max:
        raise ValueError(f"soc_min ({soc_min}) must be <= soc_max ({soc_max})")

    initial_soc = _require_finite_float(
        cfg.get("initial_soc", 0.5 * (soc_min + soc_max)),
        "initial_soc",
        min_value=soc_min,
        max_value=soc_max,
    )
    eta_c = _require_finite_float(
        cfg.get("charge_efficiency", _DEFAULT_CHARGE_EFFICIENCY),
        "charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_d = _require_finite_float(
        cfg.get("discharge_efficiency", _DEFAULT_DISCHARGE_EFFICIENCY),
        "discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    gamma = _require_finite_float(
        cfg.get("self_discharge_gamma", _DEFAULT_SELF_DISCHARGE_GAMMA),
        "self_discharge_gamma",
        min_value=0.0,
        max_value=1.0,
        strict_max=True,
    )
    alpha = 1.0 - gamma
    deg_cost = _require_finite_float(
        cfg.get("degradation_cost_eur_per_kwh", _DEFAULT_DEGRADATION_COST_EUR_PER_KWH),
        "degradation_cost_eur_per_kwh",
        min_value=0.0,
    )

    imp_cap: float | None = None
    if cfg.get("feeder_import_cap_kw") is not None:
        imp_cap = _require_finite_float(
            cfg["feeder_import_cap_kw"], "feeder_import_cap_kw", min_value=0.0
        )
    exp_cap: float | None = None
    if cfg.get("feeder_export_cap_kw") is not None:
        exp_cap = _require_finite_float(
            cfg["feeder_export_cap_kw"], "feeder_export_cap_kw", min_value=0.0
        )

    baseline_mode = _require_str(
        cfg.get("baseline_mode", "idle_feasible"), "baseline_mode"
    )
    if baseline_mode not in {"idle_feasible", "self_consumption"}:
        raise ValueError("baseline_mode must be 'idle_feasible' or 'self_consumption'")

    raw_buy = _require_sequence(
        cfg.get("buy_prices_eur_per_kwh"), "buy_prices_eur_per_kwh"
    )
    n_steps = len(raw_buy)
    if n_steps == 0:
        raise ValueError("buy_prices_eur_per_kwh must be non-empty")
    buy_prices = [
        _require_finite_float(v, f"buy_prices_eur_per_kwh[{i}]")
        for i, v in enumerate(raw_buy)
    ]

    if cfg.get("sell_prices_eur_per_kwh") is not None:
        raw_sell = _require_sequence(
            cfg["sell_prices_eur_per_kwh"], "sell_prices_eur_per_kwh"
        )
        if len(raw_sell) != n_steps:
            raise ValueError(
                f"sell_prices_eur_per_kwh length ({len(raw_sell)}) must match "
                f"buy_prices_eur_per_kwh length ({n_steps})"
            )
        sell_prices = [
            _require_finite_float(v, f"sell_prices_eur_per_kwh[{i}]")
            for i, v in enumerate(raw_sell)
        ]
    else:
        sell_prices = list(buy_prices)

    for i in range(n_steps):
        if sell_prices[i] > buy_prices[i] + _TOL:
            raise ValueError(
                f"sell_prices_eur_per_kwh[{i}] ({sell_prices[i]}) must be <= "
                f"buy_prices_eur_per_kwh[{i}] ({buy_prices[i]})"
            )

    if cfg.get("load_kw") is not None:
        raw_load = _require_sequence(cfg["load_kw"], "load_kw")
        if len(raw_load) != n_steps:
            raise ValueError(
                f"load_kw length ({len(raw_load)}) must match "
                f"buy_prices_eur_per_kwh length ({n_steps})"
            )
        load_kw = [
            _require_finite_float(v, f"load_kw[{i}]") for i, v in enumerate(raw_load)
        ]
    else:
        load_kw = [0.0] * n_steps

    # Terminal SoC bounds
    if cfg.get("terminal_soc_target") is not None:
        t_target = _require_finite_float(
            cfg["terminal_soc_target"],
            "terminal_soc_target",
            min_value=soc_min,
            max_value=soc_max,
        )
        term_soc_min = t_target
        term_soc_max = t_target
    else:
        term_soc_min = (
            _require_finite_float(
                cfg["terminal_soc_min"],
                "terminal_soc_min",
                min_value=soc_min,
                max_value=soc_max,
            )
            if cfg.get("terminal_soc_min") is not None
            else soc_min
        )
        term_soc_max = (
            _require_finite_float(
                cfg["terminal_soc_max"],
                "terminal_soc_max",
                min_value=soc_min,
                max_value=soc_max,
            )
            if cfg.get("terminal_soc_max") is not None
            else soc_max
        )
        if term_soc_min > term_soc_max:
            raise ValueError(
                f"terminal_soc_min ({term_soc_min}) must be <= "
                f"terminal_soc_max ({term_soc_max})"
            )

    e_min = soc_min * e_cap
    e_max = soc_max * e_cap
    e0 = initial_soc * e_cap
    e_term_min = term_soc_min * e_cap
    e_term_max = term_soc_max * e_cap

    # Build step transitions and exact backward terminal feasibility envelope
    transitions = [
        _build_step_transition(
            load_kw=load_kw[t],
            buy_price=buy_prices[t],
            sell_price=sell_prices[t],
            p_c_max=p_c_max,
            p_d_max=p_d_max,
            eta_c=eta_c,
            eta_d=eta_d,
            deg_cost=deg_cost,
            dt_hours=dt_hours,
            imp_cap=imp_cap,
            exp_cap=exp_cap,
            step_idx=t,
        )
        for t in range(n_steps)
    ]

    # 1) Unconditionally contractive forward reachability envelope (never divides by alpha)
    fwd_min = [0.0] * (n_steps + 1)
    fwd_max = [0.0] * (n_steps + 1)
    fwd_min[0] = e0
    fwd_max[0] = e0
    for t in range(n_steps):
        tr = transitions[t]
        lo_next = max(e_min, alpha * fwd_min[t] + tr["u_min"])
        hi_next = min(e_max, alpha * fwd_max[t] + tr["u_max"])
        if lo_next > hi_next + _FEAS_TOL:
            raise ValueError(
                f"Dispatch problem is infeasible at step {t}: reachable SoC range "
                f"[{lo_next}, {hi_next}] kWh is empty"
            )
        if lo_next > hi_next:
            mid = 0.5 * (lo_next + hi_next)
            lo_next = mid
            hi_next = mid
        fwd_min[t + 1] = lo_next
        fwd_max[t + 1] = hi_next

    term_lo = max(fwd_min[n_steps], e_term_min)
    term_hi = min(fwd_max[n_steps], e_term_max)
    if term_lo > term_hi + _FEAS_TOL:
        raise ValueError(
            f"Initial SoC energy {e0} kWh cannot reach terminal constraint "
            f"[{e_term_min}, {e_term_max}] kWh (forward reachable terminal range "
            f"[{fwd_min[n_steps]}, {fwd_max[n_steps]}] kWh)"
        )
    if term_lo > term_hi:
        mid = 0.5 * (term_lo + term_hi)
        term_lo = mid
        term_hi = mid

    # 2) Backward feasibility tightening clamped strictly inside [fwd_min[t], fwd_max[t]]
    feas_min = [0.0] * (n_steps + 1)
    feas_max = [0.0] * (n_steps + 1)
    feas_min[n_steps] = term_lo
    feas_max[n_steps] = term_hi

    for t in range(n_steps - 1, -1, -1):
        tr = transitions[t]
        u_min_t = tr["u_min"]
        u_max_t = tr["u_max"]
        if (
            alpha * fwd_max[t] + u_max_t < feas_min[t + 1] - _FEAS_TOL
            or alpha * fwd_min[t] + u_min_t > feas_max[t + 1] + _FEAS_TOL
        ):
            raise ValueError(
                f"Dispatch problem is infeasible at step {t}: terminal and feeder "
                f"constraints leave empty feasible SoC range"
            )
        if alpha * fwd_min[t] + u_max_t >= feas_min[t + 1]:
            lo_t = fwd_min[t]
        else:
            lo_t = min(
                fwd_max[t],
                max(fwd_min[t], (feas_min[t + 1] - u_max_t) / alpha),
            )
        if alpha * fwd_max[t] + u_min_t <= feas_max[t + 1]:
            hi_t = fwd_max[t]
        else:
            hi_t = max(
                fwd_min[t],
                min(fwd_max[t], (feas_max[t + 1] - u_min_t) / alpha),
            )
        if lo_t > hi_t:
            mid = 0.5 * (lo_t + hi_t)
            lo_t = mid
            hi_t = mid
        feas_min[t] = lo_t
        feas_max[t] = hi_t

    # 3) Backward DP: V_t(E_t) = min_u { h_t(u) + V_{t+1}(alpha * E_t + u) }
    # Convex steps use the Slope Trick curve; slopes contract by alpha <= 1 at
    # each step (never overflow to +-inf/NaN). A nonconvex (negative-price) step
    # switches to an exact general piecewise-linear value function, which goes
    # back to the Slope Trick curve as soon as it is convex again.
    curve = _SlopeTrickCurve(feas_min[n_steps], 0.0)
    if feas_max[n_steps] > feas_min[n_steps]:
        curve.insert_segment(0.0, feas_max[n_steps] - feas_min[n_steps])

    step_records: list[
        tuple[float, float, float, float, tuple[tuple[float, float], ...]]
    ] = [(0.0, 0.0, 0.0, 0.0, ())] * n_steps
    pl_records: list[tuple[_PiecewiseLinear, list[float], list[float]] | None] = [
        None
    ] * n_steps
    pl_value: _PiecewiseLinear | None = None
    deep_negative_steps = 0

    for t in range(n_steps - 1, -1, -1):
        tr = transitions[t]
        u_min = tr["u_min"]
        u_max = tr["u_max"]
        h_u_min = tr["h_u_min"]
        h_segments = tr["segments"]

        if tr["nonconvex_deep_negative"]:
            deep_negative_steps += 1
            if pl_value is None:
                pl_value = _curve_to_pl(curve)

        if pl_value is not None:
            h_us = [u_min]
            h_vals = [h_u_min]
            for w, s in h_segments:
                h_us.append(h_us[-1] + w)
                h_vals.append(h_vals[-1] + w * s)
            pl_records[t] = (pl_value, h_us, h_vals)
            pl_value = _pl_dispatch_step(
                pl_value, h_us, h_vals, alpha, feas_min[t], feas_max[t]
            )
            convex_curve = _pl_to_curve_if_convex(pl_value)
            if convex_curve is not None:
                curve = convex_curve
                pl_value = None
            continue

        v_left = curve.left_x
        v_right = curve.right_x
        # Reflect h_t(u) -> h_tilde_t(v) = h_t(-v) on [-u_max, -u_min]
        v_min = -u_max
        v_max = -u_min
        h_u_max = math.fsum([h_u_min, *(w * s for w, s in h_segments)])
        h_tilde_segs = [(w, -s) for w, s in reversed(h_segments)]

        x_points = curve.convolve(v_min, h_u_max, h_tilde_segs)
        step_records[t] = (
            v_min,
            v_max,
            v_left,
            v_right,
            tuple((x_points[j], h_tilde_segs[j][0]) for j in range(len(h_tilde_segs))),
        )
        curve.scale_backward(alpha)
        curve.clip_domain(feas_min[t], feas_max[t])
        curve.maybe_renormalize()

    dp_obj_eur = curve.left_y if pl_value is None else _pl_eval(*pl_value, e0)

    # 4) Exact O(T) unconditionally contractive forward primal rollout from e0
    u_opt = [0.0] * n_steps
    e_curr = e0
    for t in range(n_steps):
        y = alpha * e_curr
        pl_record = pl_records[t]
        if pl_record is not None:
            u_star = _pl_argmin_step(pl_record[0], pl_record[1], pl_record[2], y)
            u_opt[t] = u_star
            e_curr = min(feas_max[t + 1], max(feas_min[t + 1], y + u_star))
            continue
        v_min, v_max, v_left, v_right, seg_pairs = step_records[t]
        v_cum = v_min
        v_star = v_max
        found = False
        for x_j, w_j in seg_pairs:
            y_start = x_j + v_cum
            y_end = y_start + w_j
            if y <= y_start:
                v_star = v_cum
                found = True
                break
            if y <= y_end:
                v_star = y - x_j
                found = True
                break
            v_cum += w_j
        if not found:
            v_star = v_max

        lo_v = max(v_min, y - v_right)
        hi_v = min(v_max, y - v_left)
        if lo_v <= hi_v:
            v_star = min(hi_v, max(lo_v, v_star))
        else:
            v_star = 0.5 * (lo_v + hi_v)

        u_star = -v_star
        u_opt[t] = u_star
        e_curr = min(feas_max[t + 1], max(feas_min[t + 1], y + u_star))

    # Naive / uncoordinated baseline under identical terminal feasibility envelope
    u_base = [0.0] * n_steps
    e_base = e0
    for t in range(n_steps):
        tr = transitions[t]
        retained = alpha * e_base
        lo_e = max(retained + tr["u_min"], feas_min[t + 1])
        hi_e = min(retained + tr["u_max"], feas_max[t + 1])
        if lo_e > hi_e:
            mid = 0.5 * (lo_e + hi_e)
            lo_e = mid
            hi_e = mid
        if baseline_mode == "self_consumption":
            if load_kw[t] < 0.0:
                desired_u = eta_c * (-load_kw[t]) * dt_hours
            elif load_kw[t] > 0.0:
                desired_u = -(load_kw[t] * dt_hours) / eta_d
            else:
                desired_u = 0.0
        else:
            desired_u = 0.0
        target_e = min(hi_e, max(lo_e, retained + desired_u))
        u_base[t] = target_e - retained
        e_base = target_e

    flex_eval = _evaluate_schedule(
        u_opt,
        e0,
        alpha,
        e_cap,
        load_kw,
        buy_prices,
        sell_prices,
        eta_c,
        eta_d,
        deg_cost,
        dt_hours,
    )
    base_eval = _evaluate_schedule(
        u_base,
        e0,
        alpha,
        e_cap,
        load_kw,
        buy_prices,
        sell_prices,
        eta_c,
        eta_d,
        deg_cost,
        dt_hours,
    )

    # Numerical safety guard: the baseline is feasible, so the exact DP never loses
    if flex_eval["total_cost_eur"] > base_eval["total_cost_eur"] + _TOL:
        flex_eval = dict(base_eval)

    cost_savings_eur = base_eval["total_cost_eur"] - flex_eval["total_cost_eur"]
    denom = abs(base_eval["total_cost_eur"])
    cost_savings_pct = (100.0 * cost_savings_eur / denom) if denom > _TOL else 0.0
    peak_import_reduction_kw = base_eval["peak_import_kw"] - flex_eval["peak_import_kw"]
    equivalent_full_cycles = flex_eval["total_throughput_kwh"] / (2.0 * e_cap)

    return {
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "self_discharge_gamma": gamma,
        "baseline_mode": baseline_mode,
        "deep_negative_price_steps": deep_negative_steps,
        "dp_objective_eur": dp_obj_eur,
        "flexible_cost_eur": flex_eval["total_cost_eur"],
        "flexible_energy_cost_eur": flex_eval["energy_cost_eur"],
        "flexible_degradation_cost_eur": flex_eval["degradation_cost_eur"],
        "baseline_cost_eur": base_eval["total_cost_eur"],
        "baseline_energy_cost_eur": base_eval["energy_cost_eur"],
        "baseline_degradation_cost_eur": base_eval["degradation_cost_eur"],
        "cost_savings_eur": cost_savings_eur,
        "cost_savings_pct": cost_savings_pct,
        "flexible_peak_import_kw": flex_eval["peak_import_kw"],
        "baseline_peak_import_kw": base_eval["peak_import_kw"],
        "peak_import_reduction_kw": peak_import_reduction_kw,
        "flexible_peak_export_kw": flex_eval["peak_export_kw"],
        "baseline_peak_export_kw": base_eval["peak_export_kw"],
        "total_throughput_kwh": flex_eval["total_throughput_kwh"],
        "total_discharged_kwh": flex_eval["total_discharged_kwh"],
        "total_charged_kwh": flex_eval["total_charged_kwh"],
        "equivalent_full_cycles": equivalent_full_cycles,
        "terminal_soc_kwh": flex_eval["soc_kwh"][-1],
        "terminal_soc_fraction": flex_eval["soc_fraction"][-1],
        "baseline_terminal_soc_kwh": base_eval["soc_kwh"][-1],
        "baseline_terminal_soc_fraction": base_eval["soc_fraction"][-1],
        "simultaneous_charge_discharge_steps": flex_eval[
            "simultaneous_charge_discharge_steps"
        ],
        "feasible_soc_min_kwh": feas_min,
        "feasible_soc_max_kwh": feas_max,
        "schedule": {
            "soc_kwh": flex_eval["soc_kwh"],
            "soc_fraction": flex_eval["soc_fraction"],
            "charge_kw": flex_eval["charge_kw"],
            "discharge_kw": flex_eval["discharge_kw"],
            "grid_import_kw": flex_eval["grid_import_kw"],
            "grid_export_kw": flex_eval["grid_export_kw"],
        },
        "baseline_schedule": {
            "soc_kwh": base_eval["soc_kwh"],
            "soc_fraction": base_eval["soc_fraction"],
            "charge_kw": base_eval["charge_kw"],
            "discharge_kw": base_eval["discharge_kw"],
            "grid_import_kw": base_eval["grid_import_kw"],
            "grid_export_kw": base_eval["grid_export_kw"],
        },
    }


# ---------------------------------------------------------------------------
# Component 4: Second-Life Residual-Value & Repurposing Economics
# ---------------------------------------------------------------------------
def evaluate_second_life_economics(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate second-life BESS LCOS, NPV, payback, RUL, and avoided carbon.

    Models stationary second-life repurposing economics under EU Battery
    Regulation 2023/1542 (cycle + calendar SOH fade to EOL threshold, residual
    RUL + material-recovery salvage value, LCOS, NPV, simple/discounted payback,
    and avoided virgin-pack embodied carbon).

    Args:
        params: Mapping with keys:
            - ``nominal_capacity_kwh`` (float): Original BOL capacity (kWh, > 0).
            - ``initial_soh`` (float): SOH at second-life entry in (0, 1].
            - ``eol_soh_threshold`` (float, optional): Retirement SOH floor in
              (0, initial_soh), default 0.60.
            - ``soh_fade_per_efc`` (float, optional): SOH drop per equivalent
              full cycle (> 0, default 0.0001).
            - ``calendar_fade_per_year`` (float, optional): Annual calendar SOH
              fade (>= 0, default 0.015).
            - ``annual_discharged_kwh`` (float): Annual energy discharged in
              stationary service (kWh/yr, >= 0).
            - ``annual_revenue_eur`` (float): Annual gross revenue or bill
              savings (EUR/yr, >= 0).
            - ``annual_charging_cost_eur`` (float, optional): Annual charging
              energy cost (EUR/yr, >= 0, default 0.0).
            - ``round_trip_efficiency`` (float, optional): (0, 1], default 0.85.
            - ``annual_charged_kwh`` (float | None, optional): Defaults to
              ``annual_discharged_kwh / round_trip_efficiency``.
            - ``acquisition_cost_eur_per_kwh`` (float, optional): Module
              acquisition cost per entry usable kWh (default 70.0).
            - ``repurposing_bos_cost_eur_per_kwh`` (float, optional): Grading,
              BMS, PCS, BOS cost per entry usable kWh (default 80.0).
            - ``annual_om_cost_eur_per_kwh`` (float, optional): Annual O&M per
              entry usable kWh (default 6.0).
            - ``discount_rate`` (float, optional): Real WACC (>= 0, default 0.06).
            - ``project_horizon_years`` (float | None, optional): Max project
              horizon in years (> 0, default None -> runs to EOL RUL).
            - ``virgin_embodied_carbon_kg_per_kwh`` (float, optional): Virgin
              pack embodied footprint (kgCO2e/kWh, default 85.0).
            - ``repurposing_carbon_kg_per_kwh`` (float, optional): Repurposing
              process footprint (kgCO2e/kWh usable, default 12.0).
            - ``recycling_recovery_value_eur_per_kwh`` (float, optional):
              Material recovery value per nominal kWh (default 18.0).
            - ``decommissioning_cost_eur_per_kwh`` (float, optional): EOL
              decommissioning cost per nominal kWh (default 8.0).
            - ``carbon_price_eur_per_tco2`` (float, optional): Shadow carbon
              price (EUR/tCO2e, >= 0, default 0.0).

    Returns:
        Dict containing LCOS, NPV, simple/discounted payback, cycle-to-EOL,
        RUL years, residual salvage breakdown, and avoided carbon metrics.
    """
    cfg = _require_mapping(params, "params")
    nominal_kwh = _require_finite_float(
        cfg.get("nominal_capacity_kwh"),
        "nominal_capacity_kwh",
        min_value=0.0,
        strict_min=True,
    )
    initial_soh = _require_finite_float(
        cfg.get("initial_soh"),
        "initial_soh",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eol_soh = _require_finite_float(
        cfg.get("eol_soh_threshold", _DEFAULT_MIN_SOH_THRESHOLD),
        "eol_soh_threshold",
        min_value=0.0,
        max_value=initial_soh,
        strict_min=True,
        strict_max=True,
    )
    soh_fade_per_efc = _require_finite_float(
        cfg.get("soh_fade_per_efc", _DEFAULT_SOH_FADE_PER_EFC),
        "soh_fade_per_efc",
        min_value=0.0,
        strict_min=True,
    )
    calendar_fade_per_year = _require_finite_float(
        cfg.get("calendar_fade_per_year", _DEFAULT_CALENDAR_FADE_PER_YEAR),
        "calendar_fade_per_year",
        min_value=0.0,
    )
    annual_discharged_kwh = _require_finite_float(
        cfg.get("annual_discharged_kwh"),
        "annual_discharged_kwh",
        min_value=0.0,
    )
    round_trip_eff = _require_finite_float(
        cfg.get("round_trip_efficiency", 0.85),
        "round_trip_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    if cfg.get("annual_charged_kwh") is not None:
        annual_charged_kwh = _require_finite_float(
            cfg["annual_charged_kwh"], "annual_charged_kwh", min_value=0.0
        )
    else:
        annual_charged_kwh = annual_discharged_kwh / round_trip_eff

    annual_revenue_eur = _require_finite_float(
        cfg.get("annual_revenue_eur"), "annual_revenue_eur", min_value=0.0
    )
    annual_charging_cost_eur = _require_finite_float(
        cfg.get("annual_charging_cost_eur", 0.0),
        "annual_charging_cost_eur",
        min_value=0.0,
    )
    acq_eur_kwh = _require_finite_float(
        cfg.get("acquisition_cost_eur_per_kwh", _DEFAULT_ACQUISITION_COST_EUR_PER_KWH),
        "acquisition_cost_eur_per_kwh",
        min_value=0.0,
    )
    bos_eur_kwh = _require_finite_float(
        cfg.get(
            "repurposing_bos_cost_eur_per_kwh",
            _DEFAULT_REPURPOSING_BOS_COST_EUR_PER_KWH,
        ),
        "repurposing_bos_cost_eur_per_kwh",
        min_value=0.0,
    )
    om_eur_kwh = _require_finite_float(
        cfg.get("annual_om_cost_eur_per_kwh", _DEFAULT_ANNUAL_OM_COST_EUR_PER_KWH),
        "annual_om_cost_eur_per_kwh",
        min_value=0.0,
    )
    discount_rate = _require_finite_float(
        cfg.get("discount_rate", _DEFAULT_DISCOUNT_RATE),
        "discount_rate",
        min_value=0.0,
    )
    horizon_years_opt: float | None = None
    if cfg.get("project_horizon_years") is not None:
        horizon_years_opt = _require_finite_float(
            cfg["project_horizon_years"],
            "project_horizon_years",
            min_value=0.0,
            strict_min=True,
        )
    virgin_carbon_kg_kwh = _require_finite_float(
        cfg.get(
            "virgin_embodied_carbon_kg_per_kwh",
            _DEFAULT_VIRGIN_EMBODIED_CARBON_KG_PER_KWH,
        ),
        "virgin_embodied_carbon_kg_per_kwh",
        min_value=0.0,
    )
    repurposing_carbon_kg_kwh = _require_finite_float(
        cfg.get(
            "repurposing_carbon_kg_per_kwh", _DEFAULT_REPURPOSING_CARBON_KG_PER_KWH
        ),
        "repurposing_carbon_kg_per_kwh",
        min_value=0.0,
    )
    recycling_eur_kwh = _require_finite_float(
        cfg.get(
            "recycling_recovery_value_eur_per_kwh",
            _DEFAULT_RECYCLING_RECOVERY_EUR_PER_KWH,
        ),
        "recycling_recovery_value_eur_per_kwh",
        min_value=0.0,
    )
    decomm_eur_kwh = _require_finite_float(
        cfg.get(
            "decommissioning_cost_eur_per_kwh",
            _DEFAULT_DECOMMISSIONING_COST_EUR_PER_KWH,
        ),
        "decommissioning_cost_eur_per_kwh",
        min_value=0.0,
    )
    carbon_price_eur_t = _require_finite_float(
        cfg.get("carbon_price_eur_per_tco2", 0.0),
        "carbon_price_eur_per_tco2",
        min_value=0.0,
    )

    usable_entry_kwh = nominal_kwh * initial_soh
    soh_budget = initial_soh - eol_soh
    pure_cycle_to_eol = soh_budget / soh_fade_per_efc
    annual_efc = annual_discharged_kwh / nominal_kwh
    annual_soh_fade = math.fsum([calendar_fade_per_year, annual_efc * soh_fade_per_efc])

    if annual_soh_fade > 0.0:
        rul_years = soh_budget / annual_soh_fade
        cycles_to_eol = annual_efc * rul_years
    else:
        rul_years = (
            horizon_years_opt
            if horizon_years_opt is not None
            else _DEFAULT_FALLBACK_LIFETIME_YEARS
        )
        cycles_to_eol = 0.0

    effective_lifetime_years = (
        min(horizon_years_opt, rul_years)
        if horizon_years_opt is not None
        else rul_years
    )

    end_soh = max(eol_soh, initial_soh - annual_soh_fade * effective_lifetime_years)
    remaining_soh_fraction = (
        max(0.0, min(1.0, (end_soh - eol_soh) / soh_budget))
        if soh_budget > 0.0
        else 0.0
    )

    capex_acquisition_eur = acq_eur_kwh * usable_entry_kwh
    capex_repurposing_bos_eur = bos_eur_kwh * usable_entry_kwh
    total_capex_eur = math.fsum([capex_acquisition_eur, capex_repurposing_bos_eur])
    annual_om_eur = om_eur_kwh * usable_entry_kwh

    recycling_net_value_eur = (recycling_eur_kwh - decomm_eur_kwh) * nominal_kwh
    rul_residual_value_eur = remaining_soh_fraction * capex_acquisition_eur
    total_salvage_value_eur = math.fsum(
        [recycling_net_value_eur, rul_residual_value_eur]
    )

    # Build annual + fractional-final-year periods
    full_years = int(math.floor(effective_lifetime_years))
    frac_year = effective_lifetime_years - float(full_years)
    periods: list[tuple[float, float]] = [
        (float(y), 1.0) for y in range(1, full_years + 1)
    ]
    if frac_year > 1e-9:
        periods.append((effective_lifetime_years, frac_year))

    annual_net_op_cf = math.fsum(
        [annual_revenue_eur, -annual_charging_cost_eur, -annual_om_eur]
    )
    annual_op_cost = math.fsum([annual_om_eur, annual_charging_cost_eur])

    disc_cf_terms: list[float] = []
    disc_op_cost_terms: list[float] = []
    disc_energy_terms: list[float] = []
    undisc_energy_terms: list[float] = []

    cum_simple = -total_capex_eur
    cum_disc = -total_capex_eur
    simple_payback_years: float | None = 0.0 if total_capex_eur <= _TOL else None
    discounted_payback_years: float | None = 0.0 if total_capex_eur <= _TOL else None
    prev_time = 0.0

    for t_end, tau in periods:
        df = (1.0 + discount_rate) ** (-t_end)
        cf_period = tau * annual_net_op_cf
        disc_cf_period = cf_period * df
        disc_cf_terms.append(disc_cf_period)
        disc_op_cost_terms.append(tau * annual_op_cost * df)
        disc_energy_terms.append(tau * annual_discharged_kwh * df)
        undisc_energy_terms.append(tau * annual_discharged_kwh)

        if simple_payback_years is None:
            next_simple = math.fsum([cum_simple, cf_period])
            if next_simple >= 0.0 and cf_period > _TOL:
                frac = (-cum_simple) / cf_period
                simple_payback_years = prev_time + frac * tau
            cum_simple = next_simple

        if discounted_payback_years is None:
            next_disc = math.fsum([cum_disc, disc_cf_period])
            if next_disc >= 0.0 and disc_cf_period > _TOL:
                frac = (-cum_disc) / disc_cf_period
                discounted_payback_years = prev_time + frac * tau
            cum_disc = next_disc

        prev_time = t_end

    salvage_df = (1.0 + discount_rate) ** (-effective_lifetime_years)
    pv_salvage_eur = total_salvage_value_eur * salvage_df

    # Check if salvage at EOL triggers payback
    if (
        simple_payback_years is None
        and math.fsum([cum_simple, total_salvage_value_eur]) >= 0.0
    ):
        simple_payback_years = effective_lifetime_years
    if (
        discounted_payback_years is None
        and math.fsum([cum_disc, pv_salvage_eur]) >= 0.0
    ):
        discounted_payback_years = effective_lifetime_years

    pv_operating_cf_eur = math.fsum(disc_cf_terms)
    npv_eur = math.fsum([-total_capex_eur, pv_operating_cf_eur, pv_salvage_eur])

    pv_op_costs_eur = math.fsum(disc_op_cost_terms)
    pv_discharged_kwh = math.fsum(disc_energy_terms)
    total_discharged_lifetime_kwh = math.fsum(undisc_energy_terms)
    lcos_eur_per_kwh: float | None = (
        math.fsum([total_capex_eur, pv_op_costs_eur, -pv_salvage_eur])
        / pv_discharged_kwh
        if pv_discharged_kwh > _TOL
        else None
    )

    gross_virgin_carbon_kg = virgin_carbon_kg_kwh * usable_entry_kwh
    repurposing_carbon_kg = repurposing_carbon_kg_kwh * usable_entry_kwh
    net_avoided_carbon_kg = gross_virgin_carbon_kg - repurposing_carbon_kg
    avoided_carbon_per_kwh_kg = (
        net_avoided_carbon_kg / total_discharged_lifetime_kwh
        if total_discharged_lifetime_kwh > _TOL
        else 0.0
    )
    carbon_value_eur = (net_avoided_carbon_kg / 1000.0) * carbon_price_eur_t

    return {
        "nominal_capacity_kwh": nominal_kwh,
        "usable_entry_capacity_kwh": usable_entry_kwh,
        "initial_soh": initial_soh,
        "eol_soh_threshold": eol_soh,
        "end_soh": end_soh,
        "remaining_soh_fraction": remaining_soh_fraction,
        "annual_efc": annual_efc,
        "annual_soh_fade": annual_soh_fade,
        "pure_cycle_to_eol": pure_cycle_to_eol,
        "cycles_to_eol": cycles_to_eol,
        "rul_years": rul_years,
        "effective_lifetime_years": effective_lifetime_years,
        "total_capex_eur": total_capex_eur,
        "capex_acquisition_eur": capex_acquisition_eur,
        "capex_repurposing_bos_eur": capex_repurposing_bos_eur,
        "annual_om_eur": annual_om_eur,
        "annual_net_operating_cf_eur": annual_net_op_cf,
        "annual_charged_kwh": annual_charged_kwh,
        "total_discharged_lifetime_kwh": total_discharged_lifetime_kwh,
        "pv_discharged_kwh": pv_discharged_kwh,
        "recycling_net_value_eur": recycling_net_value_eur,
        "rul_residual_value_eur": rul_residual_value_eur,
        "total_salvage_value_eur": total_salvage_value_eur,
        "pv_salvage_value_eur": pv_salvage_eur,
        "npv_eur": npv_eur,
        "lcos_eur_per_kwh": lcos_eur_per_kwh,
        "simple_payback_years": simple_payback_years,
        "discounted_payback_years": discounted_payback_years,
        "gross_virgin_carbon_avoided_kg_co2e": gross_virgin_carbon_kg,
        "repurposing_carbon_kg_co2e": repurposing_carbon_kg,
        "net_avoided_carbon_kg_co2e": net_avoided_carbon_kg,
        "avoided_carbon_per_kwh_discharged_kg_co2e": avoided_carbon_per_kwh_kg,
        "carbon_value_eur": carbon_value_eur,
    }


# ---------------------------------------------------------------------------
# Component 5: Integrated End-to-End Second-Life BESS Pipeline
# ---------------------------------------------------------------------------
def analyze_second_life_bess_racks(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run integrated pack synthesis, optimal dispatch, rack sharing, and economics.

    Wires all four stages together:
    1. Synthesizes matched series strings from retired EV modules.
    2. Runs exact Slope Trick DP arbitrage & peak-shaving dispatch on the pack.
    3. Allocates pack power step-by-step across the heterogeneous parallel racks
       via exact KKT minimum-loss current sharing vs naive equal-power sharing.
    4. Annualizes dispatch energy & savings to evaluate second-life LCOS, NPV,
       payback, RUL, salvage value, and avoided virgin-pack embodied carbon.

    Args:
        params: Mapping with keys:
            - ``binning`` (Mapping): Input dict for ``synthesize_second_life_racks``.
            - ``dispatch`` (Mapping): Input dict for ``optimize_second_life_dispatch``
              (``usable_capacity_kwh``, ``max_charge_kw``, ``max_discharge_kw``
              default from the synthesized binned pack if omitted).
            - ``economics`` (Mapping, optional): Overrides for
              ``evaluate_second_life_economics`` (``nominal_capacity_kwh``,
              ``initial_soh``, ``annual_discharged_kwh``, ``annual_revenue_eur``
              default from stages 1-2; ``eol_soh_threshold`` defaults to the
              binning ``min_soh_threshold``).

    Returns:
        Dict with keys ``binning``, ``dispatch``, ``rack_sharing``,
        ``economics``, and ``summary``. ``economics["viable"]`` is False (no-go,
        zero RUL, no LCOS/NPV) when the entry SOH is at or below the EOL floor.
    """
    cfg = _require_mapping(params, "params")
    binning_params = _require_mapping(cfg.get("binning"), "binning")
    dispatch_params_in = _require_mapping(cfg.get("dispatch"), "dispatch")
    economics_overrides = (
        _require_mapping(cfg["economics"], "economics")
        if cfg.get("economics") is not None
        else {}
    )

    binning_result = synthesize_second_life_racks(binning_params)
    racks_meta = binning_result["racks"]
    if not racks_meta:
        raise ValueError(
            "No valid series strings could be assembled from the provided modules"
        )

    pack_usable_kwh = binning_result["binned_usable_capacity_kwh"]
    pack_nominal_kwh = math.fsum(r["nominal_capacity_kwh"] for r in racks_meta)
    pack_max_charge_kw = math.fsum(r["max_charge_kw"] for r in racks_meta)
    pack_max_discharge_kw = math.fsum(r["max_discharge_kw"] for r in racks_meta)

    dispatch_params = dict(dispatch_params_in)
    dispatch_params.setdefault("usable_capacity_kwh", pack_usable_kwh)
    dispatch_params.setdefault("max_charge_kw", pack_max_charge_kw)
    dispatch_params.setdefault("max_discharge_kw", pack_max_discharge_kw)

    dispatch_result = optimize_second_life_dispatch(dispatch_params)

    # Step-by-step parallel rack power sharing across the optimal dispatch horizon
    dt_hours = dispatch_result["dt_hours"]
    soc_min = _require_finite_float(
        dispatch_params.get("soc_min", _DEFAULT_SOC_MIN),
        "dispatch.soc_min",
        min_value=0.0,
        max_value=1.0,
    )
    soc_max = _require_finite_float(
        dispatch_params.get("soc_max", _DEFAULT_SOC_MAX),
        "dispatch.soc_max",
        min_value=0.0,
        max_value=1.0,
    )
    init_soc = _require_finite_float(
        dispatch_params.get("initial_soc", 0.5 * (soc_min + soc_max)),
        "dispatch.initial_soc",
        min_value=soc_min,
        max_value=soc_max,
    )
    eta_c = _require_finite_float(
        dispatch_params.get("charge_efficiency", _DEFAULT_CHARGE_EFFICIENCY),
        "dispatch.charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_d = _require_finite_float(
        dispatch_params.get("discharge_efficiency", _DEFAULT_DISCHARGE_EFFICIENCY),
        "dispatch.discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    alpha = 1.0 - dispatch_result["self_discharge_gamma"]

    rack_socs_opt = [init_soc for _ in racks_meta]
    rack_socs_naive = [init_soc for _ in racks_meta]
    opt_loss_kwh_terms: list[float] = []
    naive_loss_kwh_terms: list[float] = []
    max_kkt_res = 0.0
    total_prevented_cutoffs = 0

    charge_sched = dispatch_result["schedule"]["charge_kw"]
    discharge_sched = dispatch_result["schedule"]["discharge_kw"]

    def _step_alloc(rack_socs: Sequence[float], req_kw: float) -> dict[str, Any]:
        return allocate_parallel_rack_power(
            {
                "racks": [
                    {
                        "rack_id": r["rack_id"],
                        "usable_capacity_kwh": r["usable_capacity_kwh"],
                        "soc": rack_socs[idx] * alpha,
                        "soc_min": soc_min,
                        "soc_max": soc_max,
                        "effective_resistance_ohm": r["effective_resistance_ohm"],
                        "nominal_voltage_v": r["nominal_voltage_v"],
                        "max_charge_kw": r["max_charge_kw"],
                        "max_discharge_kw": r["max_discharge_kw"],
                        "charge_efficiency": eta_c,
                        "discharge_efficiency": eta_d,
                    }
                    for idx, r in enumerate(racks_meta)
                ],
                "requested_power_kw": req_kw,
                "dt_hours": dt_hours,
                "allow_curtailment": True,
            }
        )

    for t in range(dispatch_result["n_steps"]):
        req_kw = discharge_sched[t] - charge_sched[t]

        # The optimal and naive splits each follow their own SoC trajectory.
        step_alloc = _step_alloc(rack_socs_opt, req_kw)
        naive_alloc = _step_alloc(rack_socs_naive, req_kw)
        opt_loss_kwh_terms.append(step_alloc["optimal_ohmic_loss_kwh"])
        naive_loss_kwh_terms.append(naive_alloc["naive_ohmic_loss_kwh"])
        max_kkt_res = max(max_kkt_res, step_alloc["kkt_max_residual"])
        total_prevented_cutoffs += len(step_alloc["prevented_cutoff_racks"])
        for idx, alloc in enumerate(step_alloc["allocations"]):
            rack_socs_opt[idx] = alloc["optimal_next_soc"]
        for idx, alloc in enumerate(naive_alloc["allocations"]):
            rack_socs_naive[idx] = alloc["naive_next_soc"]

    total_opt_ohmic_loss_kwh = math.fsum(opt_loss_kwh_terms)
    total_naive_ohmic_loss_kwh = math.fsum(naive_loss_kwh_terms)
    total_ohmic_loss_savings_kwh = total_naive_ohmic_loss_kwh - total_opt_ohmic_loss_kwh

    rack_sharing_summary = {
        "n_steps": dispatch_result["n_steps"],
        "total_optimal_ohmic_loss_kwh": total_opt_ohmic_loss_kwh,
        "total_naive_ohmic_loss_kwh": total_naive_ohmic_loss_kwh,
        "total_ohmic_loss_savings_kwh": total_ohmic_loss_savings_kwh,
        "ohmic_loss_savings_pct": (
            (100.0 * total_ohmic_loss_savings_kwh / total_naive_ohmic_loss_kwh)
            if total_naive_ohmic_loss_kwh > _TOL
            else 0.0
        ),
        "max_kkt_residual": max_kkt_res,
        "total_prevented_cutoff_events": total_prevented_cutoffs,
        "final_optimal_rack_socs": rack_socs_opt,
        "final_naive_rack_socs": rack_socs_naive,
    }

    # Annualize horizon results for Stage 4 economics
    horizon_hours = float(dispatch_result["n_steps"]) * dt_hours
    annualization_factor = 8760.0 / horizon_hours
    annual_discharged_kwh = (
        dispatch_result["total_discharged_kwh"] * annualization_factor
    )
    annual_charged_kwh = dispatch_result["total_charged_kwh"] * annualization_factor
    annual_savings_eur = max(
        0.0, dispatch_result["cost_savings_eur"] * annualization_factor
    )
    # Entry SOH of the modules placed in strings, weighted by nominal capacity.
    # The series-bottleneck usable/nominal ratio also contains capacity
    # mismatch and can fall below every module SOH that passed screening.
    weighted_initial_soh = (
        math.fsum(
            r["nominal_weighted_soh"] * r["nominal_capacity_kwh"] for r in racks_meta
        )
        / pack_nominal_kwh
    )

    econ_params = dict(economics_overrides)
    econ_params.setdefault("nominal_capacity_kwh", pack_nominal_kwh)
    econ_params.setdefault("initial_soh", min(1.0, weighted_initial_soh))
    econ_params.setdefault(
        "eol_soh_threshold",
        binning_params.get("min_soh_threshold", _DEFAULT_MIN_SOH_THRESHOLD),
    )
    econ_params.setdefault("annual_discharged_kwh", annual_discharged_kwh)
    econ_params.setdefault("annual_charged_kwh", annual_charged_kwh)
    econ_params.setdefault("round_trip_efficiency", eta_c * eta_d)
    econ_params.setdefault("annual_revenue_eur", annual_savings_eur)

    entry_soh = _require_finite_float(
        econ_params["initial_soh"],
        "economics.initial_soh",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eol_soh = _require_finite_float(
        econ_params["eol_soh_threshold"],
        "economics.eol_soh_threshold",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    economics_result: dict[str, Any]
    # Tolerance: a weighted mean of equal module SOHs can round a hair above EOL.
    if entry_soh <= eol_soh + _TOL:
        economics_result = {
            "viable": False,
            "no_go_reason": "initial_soh_at_or_below_eol_soh_threshold",
            "initial_soh": entry_soh,
            "eol_soh_threshold": eol_soh,
            "rul_years": 0.0,
            "effective_lifetime_years": 0.0,
            "lcos_eur_per_kwh": None,
            "npv_eur": None,
            "net_avoided_carbon_kg_co2e": 0.0,
        }
    else:
        economics_result = {
            **evaluate_second_life_economics(econ_params),
            "viable": True,
        }

    return {
        "binning": binning_result,
        "dispatch": dispatch_result,
        "rack_sharing": rack_sharing_summary,
        "economics": economics_result,
        "summary": {
            "num_racks": binning_result["num_strings"],
            "usable_capacity_kwh": pack_usable_kwh,
            "unlocked_capacity_kwh": binning_result["unlocked_capacity_kwh"],
            "dispatch_cost_savings_eur": dispatch_result["cost_savings_eur"],
            "ohmic_loss_savings_kwh": total_ohmic_loss_savings_kwh,
            "lcos_eur_per_kwh": economics_result["lcos_eur_per_kwh"],
            "npv_eur": economics_result["npv_eur"],
            "rul_years": economics_result["rul_years"],
            "net_avoided_carbon_kg_co2e": economics_result[
                "net_avoided_carbon_kg_co2e"
            ],
        },
    }
