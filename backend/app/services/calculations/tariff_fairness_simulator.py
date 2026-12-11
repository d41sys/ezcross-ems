"""Energy community grid-cost recovery, network tariff design, and cross-subsidy fairness simulator.

Pure calculation module (stdlib-only, dict in / dict out, zero DB/network/I/O side effects,
``math.fsum`` for all floating-point summations).

Implements three integrated analytical pillars aligned with ACER/CEER network tariff
design principles and cooperative game theory:

1. **Revenue-Adequate Network Tariff Simulator** (ACER / CEER):
   Simulates heterogeneous customer and prosumer load/PV/BESS profiles under an exact
   DSO revenue requirement ``R_DSO`` (EUR) across six tariff structures:
   - ``volumetric_net``: pure volumetric charge on net grid import (EUR/kWh),
   - ``volumetric_gross``: pure volumetric charge on gross electrical demand (EUR/kWh),
   - ``non_coincident_capacity``: individual peak or contracted capacity charge (EUR/kW),
   - ``coincident_peak_capacity``: contribution to feeder top-K peak hours (EUR/kW),
   - ``two_part``: fixed standing charge (EUR/customer) + volumetric/capacity residual,
   - ``ramsey``: Ramsey-optimal inverse-elasticity pricing minimizing consumer deadweight
     loss subject to exact DSO revenue recovery (closed-form KKT and safeguarded root
     verification, supporting both Harberger quadratic-DWL and Boiteux-Lerner modes).

2. **Cooperative Game-Theoretic Cost Allocation & Core Stability**:
   For energy communities up to ``N <= 12`` members/cohorts:
   - Exact characteristic cost function ``c(S)`` over all ``2^N`` coalitions (coincident
     peak capacity + net energy import/export sharing + optional fixed coalition cost),
   - Exact Shapley value (satisfying efficiency, symmetry, dummy, and additivity),
   - Exact core stability test (maximum coalition excess ``max_{S} (sum_{i in S} x_i - c(S))``),
   - Exact least-core and exact lexicographic nucleolus via a pure-stdlib Phase-I/Phase-II
     Revised Simplex LP solver with Bland's anti-cycling rule.

3. **Distributional Fairness, Progressivity & Multi-Tariff Pareto Scorecard**:
   Computes exact Gini coefficient, Jain's fairness index, Theil T index, Atkinson A(eps)
   index, Kakwani and Suits progressivity indices (when household incomes are supplied),
   prosumer-to-non-prosumer cross-subsidy transfers (EUR and %), and exact Pareto frontier
   identification across tariff designs.
"""

from __future__ import annotations

import math
from typing import Any

# ---------------------------------------------------------------------------
# Module-level fallback constants (units noted inline)
# ---------------------------------------------------------------------------
_DEFAULT_DT_HOURS = 1.0  # hours per simulation interval
_DEFAULT_COINCIDENT_TOP_K = 1  # number of top feeder peak intervals
_DEFAULT_TWO_PART_FIXED_SHARE = 0.4  # fraction of R_DSO recovered via fixed charge
_DEFAULT_TWO_PART_RESIDUAL_BASIS = "volumetric_net"
_DEFAULT_PRICE_ELASTICITY = 0.3  # dimensionless positive |elasticity|
_DEFAULT_MARGINAL_COST_EUR_PER_KWH = 0.0  # EUR/kWh short-run marginal network cost
_DEFAULT_RAMSEY_MODE = "harberger"  # "harberger" or "lerner"
_DEFAULT_RAMSEY_VOLUME_BASIS = "volumetric_net"
_DEFAULT_BENCHMARK_TARIFF = "coincident_peak_capacity"
_DEFAULT_ATKINSON_EPSILON = 0.5  # inequality aversion parameter (> 0)
_DEFAULT_CAPACITY_RATE_EUR_PER_KW = 50.0  # EUR/kW for coalition cost games
_DEFAULT_IMPORT_RATE_EUR_PER_KWH = 0.20  # EUR/kWh for coalition cost games
_DEFAULT_EXPORT_CREDIT_EUR_PER_KWH = 0.05  # EUR/kWh for coalition cost games
_DEFAULT_FIXED_COALITION_COST_EUR = 0.0  # EUR per non-empty coalition

_MAX_COOPERATIVE_PLAYERS = 12
_REVENUE_TOL_EUR = 1e-9
_CORE_TOL_EUR = 1e-9
_ZERO_DETERMINANT_TOL = 1e-12
_LP_PIVOT_TOL = 1e-10
_LP_OPTIMALITY_TOL = 1e-10
_LP_FEASIBILITY_TOL = 1e-9
_LP_MAX_ITERATIONS = 5000


def _revenue_tol(revenue_eur: float) -> float:
    """Revenue match tolerance: 1e-9 EUR floor, widened to a few ulps at large scale."""
    return max(_REVENUE_TOL_EUR, 4.0 * math.ulp(revenue_eur))


_VALID_TARIFF_TYPES: tuple[str, ...] = (
    "volumetric_net",
    "volumetric_gross",
    "non_coincident_capacity",
    "coincident_peak_capacity",
    "two_part",
    "ramsey",
)
_VALID_RESIDUAL_BASES: frozenset[str] = frozenset(
    {
        "volumetric_net",
        "volumetric_gross",
        "non_coincident_capacity",
        "coincident_peak_capacity",
    }
)
_VALID_RAMSEY_MODES: frozenset[str] = frozenset({"harberger", "lerner"})
_VALID_RAMSEY_VOLUME_BASES: frozenset[str] = frozenset(
    {"volumetric_net", "volumetric_gross"}
)


# ---------------------------------------------------------------------------
# Strict boundary validation helpers (no bool coercion, no NaN/Inf)
# ---------------------------------------------------------------------------
def _require_mapping(value: Any, name: str) -> dict[str, Any]:
    """Validate that *value* is a dict."""
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a dict, got {type(value).__name__}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    """Validate that *value* is strictly a Python bool."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Validate that *value* is strictly an int (not bool) within bounds."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {type(value).__name__}")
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
    strict_min: bool = False,
    max_value: float | None = None,
    strict_max: bool = False,
) -> float:
    """Validate that *value* is a finite int/float (not bool) within bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min and fval <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {fval}")
        if not strict_min and fval < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {fval}")
    if max_value is not None:
        if strict_max and fval >= max_value:
            raise ValueError(f"{name} must be < {max_value}, got {fval}")
        if not strict_max and fval > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {fval}")
    return fval


def _require_float_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
    strict_min: bool = False,
) -> list[float]:
    """Validate a non-empty list/tuple of finite floats without mutating input."""
    if not isinstance(value, (list, tuple)) or len(value) == 0:
        raise ValueError(f"{name} must be a non-empty list of numbers")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(f"{name} must have length {expected_len}, got {len(value)}")
    result: list[float] = []
    for idx, item in enumerate(value):
        result.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                strict_min=strict_min,
            )
        )
    return result


def _require_non_empty_str(value: Any, name: str) -> str:
    """Validate a non-empty string."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


# ---------------------------------------------------------------------------
# Internal customer profile normalization
# ---------------------------------------------------------------------------
def _parse_customers(
    raw_customers: Any,
    *,
    dt_hours: float,
    use_bidirectional_peak: bool = False,
) -> list[dict[str, Any]]:
    """Parse and validate customer profiles into normalized internal records."""
    if not isinstance(raw_customers, (list, tuple)) or len(raw_customers) == 0:
        raise ValueError("customers must be a non-empty list of customer dicts")

    parsed: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    horizon: int | None = None

    for idx, raw in enumerate(raw_customers):
        rec = _require_mapping(raw, f"customers[{idx}]")
        cid = _require_non_empty_str(
            rec.get("customer_id", f"customer_{idx}"),
            f"customers[{idx}].customer_id",
        )
        if cid in seen_ids:
            raise ValueError(f"Duplicate customer_id: {cid!r}")
        seen_ids.add(cid)

        is_prosumer = _require_bool(
            rec.get("is_prosumer", False),
            f"customers[{idx}].is_prosumer",
        )

        has_net = "net_import_kw" in rec and rec["net_import_kw"] is not None
        has_load = "load_kw" in rec and rec["load_kw"] is not None
        if not has_net and not has_load:
            raise ValueError(
                f"customers[{idx}] must provide 'load_kw' or 'net_import_kw'"
            )

        if has_net:
            net_load_kw = _require_float_series(
                rec["net_import_kw"],
                f"customers[{idx}].net_import_kw",
                expected_len=horizon,
            )
            horizon = len(net_load_kw)
            if has_load:
                gross_load_kw = _require_float_series(
                    rec["load_kw"],
                    f"customers[{idx}].load_kw",
                    expected_len=horizon,
                    min_value=0.0,
                )
            else:
                gross_load_kw = [max(0.0, v) for v in net_load_kw]
            import_kw = [max(0.0, v) for v in net_load_kw]
            export_kw = [max(0.0, -v) for v in net_load_kw]
        else:
            gross_load_kw = _require_float_series(
                rec["load_kw"],
                f"customers[{idx}].load_kw",
                expected_len=horizon,
                min_value=0.0,
            )
            horizon = len(gross_load_kw)
            if "pv_generation_kw" in rec and rec["pv_generation_kw"] is not None:
                pv_kw = _require_float_series(
                    rec["pv_generation_kw"],
                    f"customers[{idx}].pv_generation_kw",
                    expected_len=horizon,
                    min_value=0.0,
                )
            else:
                pv_kw = [0.0] * horizon
            if "bess_net_kw" in rec and rec["bess_net_kw"] is not None:
                bess_kw = _require_float_series(
                    rec["bess_net_kw"],
                    f"customers[{idx}].bess_net_kw",
                    expected_len=horizon,
                )
            else:
                bess_kw = [0.0] * horizon

            net_load_kw = [
                gross_load_kw[t] + bess_kw[t] - pv_kw[t] for t in range(horizon)
            ]
            import_kw = [max(0.0, v) for v in net_load_kw]
            export_kw = [max(0.0, -v) for v in net_load_kw]

        net_import_kwh = math.fsum(import_kw) * dt_hours
        gross_demand_kwh = math.fsum(gross_load_kw) * dt_hours
        export_kwh = math.fsum(export_kw) * dt_hours

        if (
            "contracted_capacity_kw" in rec
            and rec["contracted_capacity_kw"] is not None
        ):
            ncp_kw = _require_finite_float(
                rec["contracted_capacity_kw"],
                f"customers[{idx}].contracted_capacity_kw",
                min_value=0.0,
            )
        elif use_bidirectional_peak:
            ncp_kw = max(abs(v) for v in net_load_kw)
        else:
            ncp_kw = max(import_kw)

        price_elasticity = _require_finite_float(
            rec.get("price_elasticity", _DEFAULT_PRICE_ELASTICITY),
            f"customers[{idx}].price_elasticity",
            min_value=0.0,
            strict_min=True,
        )
        marginal_cost = _require_finite_float(
            rec.get("marginal_cost_eur_per_kwh", _DEFAULT_MARGINAL_COST_EUR_PER_KWH),
            f"customers[{idx}].marginal_cost_eur_per_kwh",
            min_value=0.0,
        )

        annual_income_eur: float | None = None
        if "annual_income_eur" in rec and rec["annual_income_eur"] is not None:
            annual_income_eur = _require_finite_float(
                rec["annual_income_eur"],
                f"customers[{idx}].annual_income_eur",
                min_value=0.0,
                strict_min=True,
            )

        parsed.append(
            {
                "customer_id": cid,
                "is_prosumer": is_prosumer,
                "gross_load_kw": gross_load_kw,
                "net_load_kw": net_load_kw,
                "import_kw": import_kw,
                "export_kw": export_kw,
                "net_import_kwh": net_import_kwh,
                "gross_demand_kwh": gross_demand_kwh,
                "export_kwh": export_kwh,
                "ncp_kw": ncp_kw,
                "price_elasticity": price_elasticity,
                "marginal_cost_eur_per_kwh": marginal_cost,
                "annual_income_eur": annual_income_eur,
            }
        )

    return parsed


def _compute_coincident_peak_contributions(
    customers: list[dict[str, Any]],
    *,
    top_k: int,
    credit_peak_export: bool = False,
) -> tuple[list[float], list[int], float]:
    """Compute per-customer contribution (kW) during top-K aggregate feeder peak steps."""
    horizon = len(customers[0]["net_load_kw"])
    if top_k < 1 or top_k > horizon:
        raise ValueError(
            f"coincident_peak_top_k must be in [1, {horizon}], got {top_k}"
        )

    feeder_net_kw = [
        math.fsum(c["net_load_kw"][t] for c in customers) for t in range(horizon)
    ]
    feeder_import_kw = [max(0.0, v) for v in feeder_net_kw]
    max_feeder_import = max(feeder_import_kw)

    if max_feeder_import > _ZERO_DETERMINANT_TOL:
        ranked_steps = sorted(
            range(horizon),
            key=lambda t: (-feeder_import_kw[t], t),
        )
        peak_steps = ranked_steps[:top_k]
        feeder_peak_avg_kw = math.fsum(feeder_import_kw[t] for t in peak_steps) / top_k
    else:
        ranked_steps = sorted(
            range(horizon),
            key=lambda t: (-abs(feeder_net_kw[t]), t),
        )
        peak_steps = ranked_steps[:top_k]
        feeder_peak_avg_kw = (
            math.fsum(abs(feeder_net_kw[t]) for t in peak_steps) / top_k
        )

    contributions: list[float] = []
    for cust in customers:
        net_series: list[float] = cust["net_load_kw"]
        if credit_peak_export:
            contrib = math.fsum(net_series[t] for t in peak_steps) / top_k
        else:
            contrib = math.fsum(max(0.0, net_series[t]) for t in peak_steps) / top_k
        contributions.append(contrib)

    return contributions, peak_steps, feeder_peak_avg_kw


def _allocate_proportional(
    determinants: list[float],
    revenue_target_eur: float,
) -> tuple[list[float], float, bool, str | None]:
    """Allocate *revenue_target_eur* proportionally to *determinants* with exact adequacy."""
    n = len(determinants)
    if revenue_target_eur == 0.0:
        return [0.0] * n, 0.0, False, None

    total_det = math.fsum(determinants)
    if abs(total_det) <= _ZERO_DETERMINANT_TOL:
        equal_bill = revenue_target_eur / n
        return (
            [equal_bill] * n,
            0.0,
            True,
            "zero_total_billing_determinant_equal_standing_charge_fallback",
        )

    unit_rate = revenue_target_eur / total_det
    bills = [unit_rate * d for d in determinants]
    residual = revenue_target_eur - math.fsum(bills)
    if abs(residual) > 0.0:
        # Proportional floating-point refinement preserves exact symmetry and zero bills
        bills = [
            b + residual * (d / total_det) if d > 0.0 else 0.0
            for b, d in zip(bills, determinants)
        ]
    return bills, unit_rate, False, None


def _solve_ramsey_pricing(
    volumes_kwh: list[float],
    elasticities: list[float],
    marginal_costs: list[float],
    revenue_target_eur: float,
    *,
    ramsey_mode: str,
    reference_price_eur_per_kwh: float | None,
) -> dict[str, Any]:
    """Solve exact Ramsey-optimal inverse-elasticity pricing subject to revenue adequacy."""
    n = len(volumes_kwh)
    if revenue_target_eur == 0.0:
        return {
            "bills_eur": [0.0] * n,
            "unit_prices_eur_per_kwh": [0.0] * n,
            "ramsey_multiplier_lambda": 0.0,
            "kkt_residual": 0.0,
            "deadweight_loss_eur": 0.0,
            "uniform_volumetric_dwl_eur": 0.0,
            "dwl_reduction_pct": 0.0,
            "reference_price_eur_per_kwh": 0.0,
            "fallback_applied": False,
            "fallback_reason": None,
        }

    active_indices = [i for i, q in enumerate(volumes_kwh) if q > _ZERO_DETERMINANT_TOL]
    total_volume = math.fsum(volumes_kwh[i] for i in active_indices)
    if not active_indices or total_volume <= _ZERO_DETERMINANT_TOL:
        equal_bill = revenue_target_eur / n
        return {
            "bills_eur": [equal_bill] * n,
            "unit_prices_eur_per_kwh": [0.0] * n,
            "ramsey_multiplier_lambda": 0.0,
            "kkt_residual": 0.0,
            "deadweight_loss_eur": 0.0,
            "uniform_volumetric_dwl_eur": 0.0,
            "dwl_reduction_pct": 0.0,
            "reference_price_eur_per_kwh": 0.0,
            "fallback_applied": True,
            "fallback_reason": "zero_active_volume_equal_standing_charge_fallback",
        }

    p_ref = (
        reference_price_eur_per_kwh
        if reference_price_eur_per_kwh is not None
        else revenue_target_eur / total_volume
    )
    if p_ref <= 0.0:
        p_ref = 1.0

    mc_revenue = math.fsum(marginal_costs[i] * volumes_kwh[i] for i in active_indices)

    if ramsey_mode == "lerner":
        for i in active_indices:
            if marginal_costs[i] <= 0.0:
                raise ValueError(
                    "ramsey_mode='lerner' requires marginal_cost_eur_per_kwh > 0 "
                    "for all active customers"
                )
        if revenue_target_eur < mc_revenue - _revenue_tol(revenue_target_eur):
            raise ValueError(
                "ramsey_mode='lerner' requires dso_revenue_requirement_eur >= "
                "total marginal cost revenue"
            )
        eps_min = min(elasticities[i] for i in active_indices)

        def _lerner_revenue(eta: float) -> float:
            # Parameterize lambda = eps_min * (1 - eta), eta in (0, 1]
            # Denominator = (1 - eps_min/eps_i) + (eps_min/eps_i)*eta > 0
            terms: list[float] = []
            for i in active_indices:
                ratio = eps_min / elasticities[i]
                denom = (1.0 - ratio) + ratio * eta
                terms.append((marginal_costs[i] / denom) * volumes_kwh[i])
            return math.fsum(terms)

        if abs(revenue_target_eur - mc_revenue) <= _revenue_tol(revenue_target_eur):
            eta_star = 1.0
        else:
            eta_hi = 1.0
            eta_lo = 0.5
            while _lerner_revenue(eta_lo) < revenue_target_eur and eta_lo > 1e-300:
                eta_lo *= 0.5
            # Safeguarded bisection in log-space for full precision across scales
            lo_log = math.log(eta_lo)
            hi_log = math.log(eta_hi)
            eta_star = math.exp(0.5 * (lo_log + hi_log))
            for _ in range(120):
                mid_log = 0.5 * (lo_log + hi_log)
                mid_eta = math.exp(mid_log)
                rev_mid = _lerner_revenue(mid_eta)
                eta_star = mid_eta
                if abs(rev_mid - revenue_target_eur) <= 1e-13 * max(
                    1.0, revenue_target_eur
                ):
                    break
                if rev_mid > revenue_target_eur:
                    lo_log = mid_log
                else:
                    hi_log = mid_log

        lam = eps_min * (1.0 - eta_star)
        unit_prices = [0.0] * n
        for i in active_indices:
            ratio = eps_min / elasticities[i]
            denom = (1.0 - ratio) + ratio * eta_star
            unit_prices[i] = marginal_costs[i] / denom
        kkt_residual = max(
            abs(
                elasticities[i] * (unit_prices[i] - marginal_costs[i]) / unit_prices[i]
                - lam
            )
            for i in active_indices
        )
        bisection_lambda_diff = 0.0
    else:
        # Harberger quadratic DWL minimization:
        # min sum_i 0.5 * (eps_i * q_i / p_ref) * (p_i - c_i)^2
        # s.t. sum_i p_i * q_i = R_DSO, p_i >= 0
        inv_eps_vol = math.fsum(
            volumes_kwh[i] / elasticities[i] for i in active_indices
        )
        if revenue_target_eur >= mc_revenue:
            # Exact closed-form KKT solution (all p_i >= c_i >= 0)
            lam = (revenue_target_eur - mc_revenue) / inv_eps_vol
            # Cross-verify closed-form KKT root with safeguarded bisection
            lam_lo = 0.0
            lam_hi = max(1.0, lam * 2.0)

            def _harberger_pos_rev(lam_val: float) -> float:
                return math.fsum(
                    (marginal_costs[i] + lam_val / elasticities[i]) * volumes_kwh[i]
                    for i in active_indices
                )

            while _harberger_pos_rev(lam_hi) < revenue_target_eur:
                lam_hi *= 2.0
            lam_bisect = 0.5 * (lam_lo + lam_hi)
            for _ in range(100):
                lam_mid = 0.5 * (lam_lo + lam_hi)
                rev_mid = _harberger_pos_rev(lam_mid)
                lam_bisect = lam_mid
                if abs(rev_mid - revenue_target_eur) <= 1e-13 * max(
                    1.0, revenue_target_eur
                ):
                    break
                if rev_mid < revenue_target_eur:
                    lam_lo = lam_mid
                else:
                    lam_hi = lam_mid
            bisection_lambda_diff = abs(lam - lam_bisect)
            unit_prices = [0.0] * n
            for i in active_indices:
                unit_prices[i] = marginal_costs[i] + lam / elasticities[i]
            kkt_residual = max(
                abs(elasticities[i] * (unit_prices[i] - marginal_costs[i]) - lam)
                for i in active_indices
            )
        else:
            # Exact KKT with p_i >= 0 lower bound via safeguarded bisection
            lam_lo = -max(marginal_costs[i] * elasticities[i] for i in active_indices)
            lam_hi = 0.0

            def _harberger_rev(lam_val: float) -> float:
                return math.fsum(
                    max(0.0, marginal_costs[i] + lam_val / elasticities[i])
                    * volumes_kwh[i]
                    for i in active_indices
                )

            lam = 0.5 * (lam_lo + lam_hi)
            for _ in range(120):
                lam_mid = 0.5 * (lam_lo + lam_hi)
                rev_mid = _harberger_rev(lam_mid)
                lam = lam_mid
                if abs(rev_mid - revenue_target_eur) <= 1e-13 * max(
                    1.0, revenue_target_eur
                ):
                    break
                if rev_mid < revenue_target_eur:
                    lam_lo = lam_mid
                else:
                    lam_hi = lam_mid
            bisection_lambda_diff = 0.0
            unit_prices = [0.0] * n
            for i in active_indices:
                unit_prices[i] = max(0.0, marginal_costs[i] + lam / elasticities[i])
            kkt_residual = max(
                abs(elasticities[i] * (unit_prices[i] - marginal_costs[i]) - lam)
                if unit_prices[i] > 0.0
                else max(0.0, lam - elasticities[i] * (-marginal_costs[i]))
                for i in active_indices
            )

    bills = [unit_prices[i] * volumes_kwh[i] for i in range(n)]
    residual = revenue_target_eur - math.fsum(bills)
    if abs(residual) > 0.0:
        bill_sum = math.fsum(bills)
        if bill_sum > _ZERO_DETERMINANT_TOL:
            bills = [b + residual * (b / bill_sum) if b > 0.0 else 0.0 for b in bills]
            for i in active_indices:
                unit_prices[i] = bills[i] / volumes_kwh[i]

    # Harberger deadweight loss triangle (EUR) relative to marginal cost
    ramsey_dwl = (
        0.5
        / p_ref
        * math.fsum(
            elasticities[i]
            * volumes_kwh[i]
            * ((unit_prices[i] - marginal_costs[i]) ** 2)
            for i in active_indices
        )
    )
    uniform_price = revenue_target_eur / total_volume
    uniform_dwl = (
        0.5
        / p_ref
        * math.fsum(
            elasticities[i]
            * volumes_kwh[i]
            * ((uniform_price - marginal_costs[i]) ** 2)
            for i in active_indices
        )
    )
    dwl_reduction_pct = (
        ((uniform_dwl - ramsey_dwl) / uniform_dwl) * 100.0
        if uniform_dwl > _ZERO_DETERMINANT_TOL
        else 0.0
    )

    return {
        "bills_eur": bills,
        "unit_prices_eur_per_kwh": unit_prices,
        "ramsey_multiplier_lambda": lam,
        "kkt_residual": kkt_residual,
        "bisection_lambda_diff": bisection_lambda_diff,
        "deadweight_loss_eur": ramsey_dwl,
        "uniform_volumetric_dwl_eur": uniform_dwl,
        "dwl_reduction_pct": dwl_reduction_pct,
        "reference_price_eur_per_kwh": p_ref,
        "fallback_applied": False,
        "fallback_reason": None,
    }


def _compute_harberger_dwl_for_bills(
    bills_eur: list[float],
    volumes_kwh: list[float],
    elasticities: list[float],
    marginal_costs: list[float],
    revenue_target_eur: float,
) -> float:
    """Compute effective Harberger deadweight loss (EUR) induced by average customer prices."""
    active_indices = [i for i, q in enumerate(volumes_kwh) if q > _ZERO_DETERMINANT_TOL]
    total_vol = math.fsum(volumes_kwh[i] for i in active_indices)
    if (
        not active_indices
        or total_vol <= _ZERO_DETERMINANT_TOL
        or revenue_target_eur <= 0.0
    ):
        return 0.0
    p_ref = revenue_target_eur / total_vol
    return (
        0.5
        / p_ref
        * math.fsum(
            elasticities[i]
            * volumes_kwh[i]
            * ((bills_eur[i] / volumes_kwh[i] - marginal_costs[i]) ** 2)
            for i in active_indices
        )
    )


# ---------------------------------------------------------------------------
# Distributional fairness & progressivity metrics (pure math.fsum)
# ---------------------------------------------------------------------------
def _gini_coefficient(values: list[float]) -> float:
    """Exact Gini coefficient in [0, 1) for non-negative values."""
    n = len(values)
    if n <= 1:
        return 0.0
    total = math.fsum(values)
    if total <= _ZERO_DETERMINANT_TOL:
        return 0.0
    ordered = sorted(values)
    weighted = math.fsum((2 * (k + 1) - n - 1) * val for k, val in enumerate(ordered))
    return max(0.0, weighted / (n * total))


def _jains_fairness_index(values: list[float]) -> float:
    """Exact Jain's fairness index in [1/N, 1] for non-negative values."""
    n = len(values)
    if n <= 1:
        return 1.0
    max_val = max(abs(v) for v in values)
    if max_val <= _ZERO_DETERMINANT_TOL:
        return 1.0
    scaled = [v / max_val for v in values]
    s1 = math.fsum(scaled)
    s2 = math.fsum(v * v for v in scaled)
    if s2 <= _ZERO_DETERMINANT_TOL:
        return 1.0
    return max(0.0, min(1.0, (s1 * s1) / (n * s2)))


def _theil_t_index(values: list[float]) -> float:
    """Exact Theil T index GE(1) in [0, ln(N)] for non-negative values."""
    n = len(values)
    if n <= 1:
        return 0.0
    total = math.fsum(values)
    if total <= _ZERO_DETERMINANT_TOL:
        return 0.0
    mean_val = total / n
    terms = [(v / mean_val) * math.log(v / mean_val) for v in values if v > 0.0]
    return max(0.0, math.fsum(terms) / n)


def _atkinson_index(values: list[float], epsilon: float) -> float:
    """Exact Atkinson inequality index A(epsilon) in [0, 1] for non-negative values."""
    n = len(values)
    if n <= 1:
        return 0.0
    total = math.fsum(values)
    if total <= _ZERO_DETERMINANT_TOL:
        return 0.0
    mean_val = total / n
    has_zero = any(v <= 0.0 for v in values)
    if abs(epsilon - 1.0) <= 1e-12:
        if has_zero:
            return 1.0
        geo_mean = math.exp(math.fsum(math.log(v) for v in values) / n)
        return max(0.0, min(1.0, 1.0 - geo_mean / mean_val))
    if epsilon > 1.0 and has_zero:
        return 1.0
    power = 1.0 - epsilon
    scaled = [v / mean_val for v in values]
    mean_pow = math.fsum(math.pow(v, power) if v > 0.0 else 0.0 for v in scaled) / n
    if mean_pow <= 0.0:
        return 1.0
    ede_ratio = math.pow(mean_pow, 1.0 / power)
    return max(0.0, min(1.0, 1.0 - ede_ratio))


def _kakwani_and_suits_indices(
    bills: list[float],
    incomes: list[float],
) -> dict[str, float]:
    """Compute exact Income Gini, Bill Concentration Index, Kakwani, and Suits indices.

    Identical incomes are pooled (replacing each tied member's bill with the group mean)
    so results are strictly invariant to input ordering of equal-income households.
    """
    n = len(bills)
    if n <= 1:
        return {
            "income_gini": 0.0,
            "bill_concentration_index": 0.0,
            "kakwani_progressivity_index": 0.0,
            "suits_progressivity_index": 0.0,
        }

    total_income = math.fsum(incomes)
    total_bills = math.fsum(bills)
    income_gini = _gini_coefficient(incomes)
    if total_bills <= _ZERO_DETERMINANT_TOL:
        return {
            "income_gini": income_gini,
            "bill_concentration_index": 0.0,
            "kakwani_progressivity_index": 0.0,
            "suits_progressivity_index": 0.0,
        }

    # Sort by ascending income and pool exact income ties
    order = sorted(range(n), key=lambda idx: incomes[idx])
    grouped_incomes: list[float] = []
    grouped_bills: list[float] = []
    idx = 0
    while idx < n:
        end = idx + 1
        base_inc = incomes[order[idx]]
        while end < n and incomes[order[end]] == base_inc:
            end += 1
        count = end - idx
        mean_bill = math.fsum(bills[order[k]] for k in range(idx, end)) / count
        for _ in range(count):
            grouped_incomes.append(base_inc)
            grouped_bills.append(mean_bill)
        idx = end

    # Exact trapezoidal Lorenz / concentration / Suits curves
    cum_p_prev = 0.0
    cum_l_prev = 0.0
    cum_t_prev = 0.0
    inc_running = 0.0
    bill_running = 0.0

    conc_area_terms: list[float] = []
    suits_area_terms: list[float] = []

    for k in range(n):
        inc_running = math.fsum((inc_running, grouped_incomes[k]))
        bill_running = math.fsum((bill_running, grouped_bills[k]))
        cum_p = (k + 1) / n
        cum_l = inc_running / total_income
        cum_t = bill_running / total_bills

        conc_area_terms.append((cum_p - cum_p_prev) * (cum_t + cum_t_prev))
        suits_area_terms.append((cum_l - cum_l_prev) * (cum_t + cum_t_prev))

        cum_p_prev = cum_p
        cum_l_prev = cum_l
        cum_t_prev = cum_t

    bill_conc = 1.0 - math.fsum(conc_area_terms)
    suits = 1.0 - math.fsum(suits_area_terms)
    kakwani = bill_conc - income_gini

    return {
        "income_gini": income_gini,
        "bill_concentration_index": bill_conc,
        "kakwani_progressivity_index": kakwani,
        "suits_progressivity_index": suits,
    }


def _compute_cross_subsidy(
    bills: list[float],
    benchmark_bills: list[float],
    is_prosumer_flags: list[bool],
) -> dict[str, float]:
    """Quantify prosumer vs non-prosumer cross-subsidy transfer relative to benchmark."""
    prosumer_bill = math.fsum(b for b, flag in zip(bills, is_prosumer_flags) if flag)
    non_prosumer_bill = math.fsum(
        b for b, flag in zip(bills, is_prosumer_flags) if not flag
    )
    bench_prosumer = math.fsum(
        b for b, flag in zip(benchmark_bills, is_prosumer_flags) if flag
    )
    bench_non_prosumer = math.fsum(
        b for b, flag in zip(benchmark_bills, is_prosumer_flags) if not flag
    )
    total_bill = math.fsum(bills)

    # Positive value => non-prosumers pay MORE than benchmark (subsidizing prosumers)
    transfer_to_prosumers_eur = bench_prosumer - prosumer_bill
    non_prosumer_excess_eur = non_prosumer_bill - bench_non_prosumer

    transfer_pct_of_revenue = (
        (transfer_to_prosumers_eur / total_bill) * 100.0
        if total_bill > _ZERO_DETERMINANT_TOL
        else 0.0
    )
    prosumer_shift_pct = (
        ((prosumer_bill - bench_prosumer) / bench_prosumer) * 100.0
        if bench_prosumer > _ZERO_DETERMINANT_TOL
        else 0.0
    )
    non_prosumer_shift_pct = (
        ((non_prosumer_bill - bench_non_prosumer) / bench_non_prosumer) * 100.0
        if bench_non_prosumer > _ZERO_DETERMINANT_TOL
        else 0.0
    )

    return {
        "prosumer_total_bill_eur": prosumer_bill,
        "non_prosumer_total_bill_eur": non_prosumer_bill,
        "benchmark_prosumer_total_bill_eur": bench_prosumer,
        "benchmark_non_prosumer_total_bill_eur": bench_non_prosumer,
        "cross_subsidy_to_prosumers_eur": transfer_to_prosumers_eur,
        "non_prosumer_excess_burden_eur": non_prosumer_excess_eur,
        "cross_subsidy_pct_of_dso_revenue": transfer_pct_of_revenue,
        "prosumer_bill_shift_pct": prosumer_shift_pct,
        "non_prosumer_bill_shift_pct": non_prosumer_shift_pct,
    }


# ---------------------------------------------------------------------------
# Pure-stdlib linear algebra & Phase-I/Phase-II Revised Simplex LP solver
# ---------------------------------------------------------------------------
def _solve_dense_linear_system(
    matrix: list[list[float]],
    rhs: list[float],
) -> list[float]:
    """Solve ``matrix @ x = rhs`` via Gaussian elimination with partial pivoting."""
    m = len(rhs)
    if m == 0:
        return []
    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]

    for col in range(m):
        pivot_row = col
        max_abs = abs(aug[col][col])
        for row in range(col + 1, m):
            cand = abs(aug[row][col])
            if cand > max_abs:
                max_abs = cand
                pivot_row = row
        if max_abs <= 1e-14:
            raise ValueError("Singular linear system encountered in LP basis solve")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        pivot = aug[col][col]
        for row in range(col + 1, m):
            factor = aug[row][col] / pivot
            if factor != 0.0:
                aug[row][col] = 0.0
                for k in range(col + 1, m + 1):
                    aug[row][k] -= factor * aug[col][k]

    sol = [0.0] * m
    for row in range(m - 1, -1, -1):
        known = math.fsum(aug[row][k] * sol[k] for k in range(row + 1, m))
        sol[row] = (aug[row][m] - known) / aug[row][row]
    return sol


def _solve_basis_and_transpose(
    columns: list[list[float]],
    basis: list[int],
    rhs: list[float],
    *,
    transpose: bool = False,
) -> list[float]:
    """Solve ``B x = rhs`` or ``B^T x = rhs`` where columns of B are ``columns[basis[j]]``."""
    m = len(basis)
    if transpose:
        mat = [[columns[basis[row]][col] for col in range(m)] for row in range(m)]
    else:
        mat = [[columns[basis[col]][row] for col in range(m)] for row in range(m)]
    return _solve_dense_linear_system(mat, rhs)


def _run_revised_simplex_phase(
    columns: list[list[float]],
    costs: list[float],
    rhs: list[float],
    basis: list[int],
    *,
    max_iterations: int,
) -> dict[str, Any]:
    """Execute Revised Simplex with Dantzig pricing + Bland anti-cycling safeguard."""
    m = len(rhs)
    num_vars = len(columns)
    in_basis = [False] * num_vars
    for b_idx in basis:
        in_basis[b_idx] = True

    cost_scale = max(1.0, max((abs(c) for c in costs), default=1.0))
    scaled_costs = [c / cost_scale for c in costs]

    use_bland = False
    degenerate_streak = 0
    iterations = 0

    while iterations < max_iterations:
        c_b = [scaled_costs[idx] for idx in basis]
        pi = _solve_basis_and_transpose(columns, basis, c_b, transpose=True)
        x_b = _solve_basis_and_transpose(columns, basis, rhs, transpose=False)

        # Clean tiny negative numerical noise in x_b
        for i in range(m):
            if -1e-11 <= x_b[i] < 0.0:
                x_b[i] = 0.0

        entering = -1
        best_rc = -_LP_OPTIMALITY_TOL
        for j in range(num_vars):
            if in_basis[j]:
                continue
            col_j = columns[j]
            rc = scaled_costs[j] - math.fsum(pi[i] * col_j[i] for i in range(m))
            if rc < -_LP_OPTIMALITY_TOL:
                if use_bland:
                    entering = j
                    break
                if rc < best_rc:
                    best_rc = rc
                    entering = j

        if entering == -1:
            # Optimal basis reached
            unscaled_pi = [p * cost_scale for p in pi]
            obj_val = math.fsum(costs[basis[i]] * x_b[i] for i in range(m))
            return {
                "status": "optimal",
                "basis": basis[:],
                "x_b": x_b,
                "duals": unscaled_pi,
                "objective": obj_val,
                "iterations": iterations,
            }

        direction = _solve_basis_and_transpose(
            columns, basis, columns[entering], transpose=False
        )

        leaving_pos = -1
        min_ratio = math.inf
        best_pivot_mag = 0.0

        for i in range(m):
            d_i = direction[i]
            if d_i > _LP_PIVOT_TOL:
                ratio = x_b[i] / d_i
                if ratio < min_ratio - 1e-12:
                    min_ratio = ratio
                    leaving_pos = i
                    best_pivot_mag = d_i
                elif abs(ratio - min_ratio) <= 1e-12:
                    if use_bland:
                        if basis[i] < basis[leaving_pos]:
                            leaving_pos = i
                            best_pivot_mag = d_i
                    elif d_i > best_pivot_mag:
                        leaving_pos = i
                        best_pivot_mag = d_i

        if leaving_pos == -1:
            return {
                "status": "unbounded",
                "basis": basis[:],
                "x_b": x_b,
                "duals": [p * cost_scale for p in pi],
                "objective": -math.inf,
                "iterations": iterations,
            }

        if min_ratio <= 1e-12:
            degenerate_streak += 1
            if degenerate_streak >= 3:
                use_bland = True
        else:
            degenerate_streak = 0
            use_bland = False

        leaving_var = basis[leaving_pos]
        in_basis[leaving_var] = False
        in_basis[entering] = True
        basis[leaving_pos] = entering
        iterations += 1

    return {
        "status": "iteration_limit",
        "basis": basis[:],
        "x_b": [],
        "duals": [],
        "objective": math.nan,
        "iterations": iterations,
    }


def _solve_lp_revised_simplex(
    columns: list[list[float]],
    costs: list[float],
    rhs: list[float],
    *,
    max_iterations: int = _LP_MAX_ITERATIONS,
) -> dict[str, Any]:
    """Solve ``min c^T z  s.t.  A z = b, z >= 0`` via Phase-I/Phase-II Revised Simplex.

    Args:
        columns: List of column vectors ``A[:, j]``, each of length ``m``.
        costs: Objective coefficients ``c[j]`` of length ``n_vars``.
        rhs: Right-hand-side vector ``b`` of length ``m``.
        max_iterations: Maximum simplex pivots per phase.

    Returns:
        Dict with keys ``status``, ``x``, ``duals``, ``objective``, ``iterations``,
        ``primal_residual``, ``dual_residual``.
    """
    m = len(rhs)
    num_vars = len(columns)
    if m == 0 or num_vars == 0:
        raise ValueError("LP requires non-empty constraints and variables")

    # Normalize signs so rhs[i] >= 0
    row_signs = [1.0 if rhs[i] >= 0.0 else -1.0 for i in range(m)]
    norm_rhs = [rhs[i] * row_signs[i] for i in range(m)]
    norm_cols = [
        [columns[j][i] * row_signs[i] for i in range(m)] for j in range(num_vars)
    ]

    # Phase I: artificial variables form identity basis
    p1_cols = list(norm_cols)
    for i in range(m):
        e_i = [0.0] * m
        e_i[i] = 1.0
        p1_cols.append(e_i)
    p1_costs = [0.0] * num_vars + [1.0] * m
    p1_basis = [num_vars + i for i in range(m)]

    p1_res = _run_revised_simplex_phase(
        p1_cols, p1_costs, norm_rhs, p1_basis, max_iterations=max_iterations
    )
    if p1_res["status"] != "optimal":
        return {
            "status": f"phase1_{p1_res['status']}",
            "x": [0.0] * num_vars,
            "duals": [0.0] * m,
            "objective": math.nan,
            "iterations": p1_res["iterations"],
            "primal_residual": math.inf,
            "dual_residual": math.inf,
        }
    if p1_res["objective"] > _LP_FEASIBILITY_TOL:
        return {
            "status": "infeasible",
            "x": [0.0] * num_vars,
            "duals": [0.0] * m,
            "objective": math.inf,
            "iterations": p1_res["iterations"],
            "primal_residual": p1_res["objective"],
            "dual_residual": math.inf,
        }

    # Drive any zero-valued artificial variables out of the basis
    basis = list(p1_res["basis"])
    active_rows = list(range(m))
    in_basis = set(basis)

    pos = 0
    while pos < len(basis):
        if basis[pos] >= num_vars:
            swapped = False
            for j in range(num_vars):
                if j in in_basis:
                    continue
                direction = _solve_basis_and_transpose(
                    p1_cols, basis, p1_cols[j], transpose=False
                )
                if abs(direction[pos]) > _LP_PIVOT_TOL:
                    in_basis.remove(basis[pos])
                    basis[pos] = j
                    in_basis.add(j)
                    swapped = True
                    break
            if not swapped:
                # Redundant equality row: remove artificial row cleanly
                local_row = basis[pos] - num_vars
                active_rows.pop(local_row)
                basis.pop(pos)
                p1_cols = [
                    [norm_cols[j][r] for r in active_rows] for j in range(num_vars)
                ]
                for idx_r in range(len(active_rows)):
                    e_r = [0.0] * len(active_rows)
                    e_r[idx_r] = 1.0
                    p1_cols.append(e_r)
                basis = [
                    b if b < num_vars else (b - 1 if (b - num_vars) > local_row else b)
                    for b in basis
                ]
                in_basis = set(basis)
                continue
        pos += 1

    red_rhs = [norm_rhs[r] for r in active_rows]
    red_cols = [[norm_cols[j][r] for r in active_rows] for j in range(num_vars)]

    # Phase II on original columns and costs
    p2_res = _run_revised_simplex_phase(
        red_cols, costs, red_rhs, basis, max_iterations=max_iterations
    )
    total_iters = int(p1_res["iterations"]) + int(p2_res["iterations"])
    if p2_res["status"] != "optimal":
        return {
            "status": str(p2_res["status"]),
            "x": [0.0] * num_vars,
            "duals": [0.0] * m,
            "objective": float(p2_res["objective"]),
            "iterations": total_iters,
            "primal_residual": math.inf,
            "dual_residual": math.inf,
        }

    x_full = [0.0] * num_vars
    for b_idx, val in zip(p2_res["basis"], p2_res["x_b"]):
        x_full[b_idx] = val

    # Un-normalize duals back to original row signs
    duals_full = [0.0] * m
    for r_pos, orig_row in enumerate(active_rows):
        duals_full[orig_row] = p2_res["duals"][r_pos] * row_signs[orig_row]

    # Exact residuals check
    primal_res = 0.0
    for i in range(m):
        lhs = math.fsum(
            columns[j][i] * x_full[j] for j in range(num_vars) if x_full[j] != 0.0
        )
        primal_res = max(primal_res, abs(lhs - rhs[i]))

    dual_res = 0.0
    for j in range(num_vars):
        rc = costs[j] - math.fsum(columns[j][i] * duals_full[i] for i in range(m))
        if rc < 0.0:
            dual_res = max(dual_res, -rc)

    return {
        "status": "optimal",
        "x": x_full,
        "duals": duals_full,
        "objective": float(p2_res["objective"]),
        "iterations": total_iters,
        "primal_residual": primal_res,
        "dual_residual": dual_res,
    }


# ---------------------------------------------------------------------------
# Cooperative game theory: characteristic costs, Shapley, core, least-core, nucleolus
# ---------------------------------------------------------------------------
def _normalize_characteristic_costs(
    player_ids: list[str],
    raw_costs: Any,
) -> list[float]:
    """Normalize a coalition cost mapping into a dense list of length ``2^N``."""
    n = len(player_ids)
    if n < 1 or n > _MAX_COOPERATIVE_PLAYERS:
        raise ValueError(
            f"Cooperative game supports 1 <= N <= {_MAX_COOPERATIVE_PLAYERS} players, got {n}"
        )
    num_coalitions = 1 << n
    id_to_bit = {pid: 1 << idx for idx, pid in enumerate(player_ids)}

    costs: list[float | None] = [None] * num_coalitions
    costs[0] = 0.0

    if isinstance(raw_costs, (list, tuple)):
        if len(raw_costs) != num_coalitions:
            raise ValueError(
                f"characteristic_costs list must have length {num_coalitions}, "
                f"got {len(raw_costs)}"
            )
        for mask, val in enumerate(raw_costs):
            costs[mask] = _require_finite_float(val, f"characteristic_costs[{mask}]")
    elif isinstance(raw_costs, dict):
        for key, val in raw_costs.items():
            c_val = _require_finite_float(val, f"characteristic_costs[{key!r}]")
            mask = _parse_coalition_key(key, id_to_bit, num_coalitions)
            costs[mask] = c_val
    else:
        raise ValueError("characteristic_costs must be a dict or list of length 2^N")

    if abs(costs[0] or 0.0) > _REVENUE_TOL_EUR:
        raise ValueError(f"Empty coalition cost c(empty) must be 0.0, got {costs[0]}")
    costs[0] = 0.0

    missing = [mask for mask, val in enumerate(costs) if val is None]
    if missing:
        raise ValueError(
            f"characteristic_costs is missing {len(missing)} coalition(s), "
            f"first missing mask={missing[0]}"
        )
    return [float(v) for v in costs if v is not None]


def _parse_coalition_key(
    key: Any,
    id_to_bit: dict[str, int],
    num_coalitions: int,
) -> int:
    """Convert a coalition key (int mask, set/tuple/list of player_ids, or CSV str) to bitmask."""
    if not isinstance(key, bool) and isinstance(key, int):
        if key < 0 or key >= num_coalitions:
            raise ValueError(
                f"Coalition bitmask {key} out of range [0, {num_coalitions - 1}]"
            )
        return key
    if isinstance(key, (frozenset, set, tuple, list)):
        mask = 0
        for member in key:
            if not isinstance(member, str) or member not in id_to_bit:
                raise ValueError(f"Unknown coalition member {member!r}")
            mask |= id_to_bit[member]
        return mask
    if isinstance(key, str):
        stripped = key.strip()
        if stripped == "":
            return 0
        if stripped in id_to_bit:
            return id_to_bit[stripped]
        mask = 0
        for part in stripped.split(","):
            name = part.strip()
            if name not in id_to_bit:
                raise ValueError(f"Unknown coalition member {name!r} in key {key!r}")
            mask |= id_to_bit[name]
        return mask
    raise ValueError(f"Unsupported coalition key type: {type(key).__name__}")


def _build_characteristic_costs_from_customers(
    customers: list[dict[str, Any]],
    *,
    dt_hours: float,
    capacity_rate_eur_per_kw: float,
    import_rate_eur_per_kwh: float,
    export_credit_eur_per_kwh: float,
    fixed_coalition_cost_eur: float,
    coincident_peak_top_k: int,
    scale_to_revenue_requirement_eur: float | None,
) -> list[float]:
    """Compute exact coalition cost c(S) for all 2^N coalitions from customer profiles."""
    n = len(customers)
    if n < 1 or n > _MAX_COOPERATIVE_PLAYERS:
        raise ValueError(
            f"Cooperative game supports 1 <= N <= {_MAX_COOPERATIVE_PLAYERS} players, got {n}"
        )
    horizon = len(customers[0]["net_load_kw"])
    if coincident_peak_top_k < 1 or coincident_peak_top_k > horizon:
        raise ValueError(
            f"coincident_peak_top_k must be in [1, {horizon}], got {coincident_peak_top_k}"
        )

    num_coalitions = 1 << n
    net_profiles: list[list[float]] = [c["net_load_kw"] for c in customers]
    # Incremental coalition net-load computation via Gray-like / lowest-set-bit recurrence
    coalition_loads: list[list[float]] = [[0.0] * horizon]
    costs: list[float] = [0.0] * num_coalitions

    for mask in range(1, num_coalitions):
        lsb = mask & -mask
        player_idx = lsb.bit_length() - 1
        prev_mask = mask ^ lsb
        prev_load = coalition_loads[prev_mask]
        p_load = net_profiles[player_idx]
        cur_load = [prev_load[t] + p_load[t] for t in range(horizon)]
        coalition_loads.append(cur_load)

        imports = [max(0.0, v) for v in cur_load]
        exports = [max(0.0, -v) for v in cur_load]
        import_kwh = math.fsum(imports) * dt_hours
        export_kwh = math.fsum(exports) * dt_hours

        if coincident_peak_top_k == 1:
            peak_kw = max(imports)
        else:
            top_vals = sorted(imports, reverse=True)[:coincident_peak_top_k]
            peak_kw = math.fsum(top_vals) / coincident_peak_top_k

        costs[mask] = (
            capacity_rate_eur_per_kw * peak_kw
            + import_rate_eur_per_kwh * import_kwh
            - export_credit_eur_per_kwh * export_kwh
            + fixed_coalition_cost_eur
        )

    grand_cost = costs[num_coalitions - 1]
    if (
        scale_to_revenue_requirement_eur is not None
        and abs(grand_cost) > _ZERO_DETERMINANT_TOL
    ):
        factor = scale_to_revenue_requirement_eur / grand_cost
        costs = [c * factor for c in costs]
        costs[0] = 0.0

    return costs


def _mask_to_player_ids(mask: int, player_ids: list[str]) -> list[str]:
    """Decode bitmask into sorted list of player_ids."""
    return [pid for idx, pid in enumerate(player_ids) if (mask >> idx) & 1]


def _compute_shapley_values(n: int, costs: list[float]) -> list[float]:
    """Compute exact Shapley values for an N-player cost game (O(N * 2^(N-1)))."""
    fact_n = math.factorial(n)
    weights = [
        (math.factorial(k) * math.factorial(n - k - 1)) / fact_n for k in range(n)
    ]
    num_coalitions = 1 << n
    shapley: list[float] = []
    for i in range(n):
        bit = 1 << i
        terms: list[float] = []
        for mask in range(num_coalitions):
            if (mask & bit) == 0:
                marginal = costs[mask | bit] - costs[mask]
                terms.append(weights[mask.bit_count()] * marginal)
        shapley.append(math.fsum(terms))
    return shapley


def _evaluate_core_for_allocation(
    player_ids: list[str],
    costs: list[float],
    allocation: list[float],
    *,
    tol: float = _CORE_TOL_EUR,
) -> dict[str, Any]:
    """Evaluate exact core stability and coalition excesses for an allocation vector."""
    n = len(player_ids)
    full_mask = (1 << n) - 1
    grand_cost = costs[full_mask]
    eff_error = abs(math.fsum(allocation) - grand_cost)

    if n == 1:
        individually_rational = allocation[0] <= costs[1] + tol
        return {
            "is_in_core": eff_error <= tol and individually_rational,
            "efficiency_error_eur": eff_error,
            "max_excess_eur": 0.0,
            "min_excess_eur": 0.0,
            "worst_coalition": [],
            "blocking_coalitions_count": 0,
            "individually_rational": individually_rational,
        }

    # Incremental coalition sum of allocation via LSB recurrence
    alloc_sums: list[float] = [0.0] * (1 << n)
    max_excess = -math.inf
    min_excess = math.inf
    worst_mask = 1
    blocking_count = 0

    for mask in range(1, full_mask):
        lsb = mask & -mask
        p_idx = lsb.bit_length() - 1
        alloc_sums[mask] = alloc_sums[mask ^ lsb] + allocation[p_idx]
        excess = alloc_sums[mask] - costs[mask]
        if excess > max_excess:
            max_excess = excess
            worst_mask = mask
        if excess < min_excess:
            min_excess = excess
        if excess > tol:
            blocking_count += 1

    individually_rational = all(allocation[i] <= costs[1 << i] + tol for i in range(n))
    is_in_core = eff_error <= tol and max_excess <= tol

    return {
        "is_in_core": is_in_core,
        "efficiency_error_eur": eff_error,
        "max_excess_eur": max_excess,
        "min_excess_eur": min_excess,
        "worst_coalition": _mask_to_player_ids(worst_mask, player_ids),
        "blocking_coalitions_count": blocking_count,
        "individually_rational": individually_rational,
    }


def _vector_in_orthonormal_span(
    vec: list[float],
    ortho_basis: list[list[float]],
    *,
    tol: float = 1e-10,
) -> tuple[bool, list[float]]:
    """Test whether *vec* lies in span(ortho_basis) via twice-applied Modified Gram-Schmidt."""
    residual = vec[:]
    for _ in range(2):
        for q in ortho_basis:
            proj = math.fsum(residual[i] * q[i] for i in range(len(vec)))
            residual = [residual[i] - proj * q[i] for i in range(len(vec))]
    norm = math.sqrt(math.fsum(v * v for v in residual))
    if norm <= tol:
        return True, []
    return False, [v / norm for v in residual]


def _solve_stage_dual_lp(
    n: int,
    costs: list[float],
    eq_rows: list[list[float]],
    eq_rhs: list[float],
    active_masks: list[int],
) -> dict[str, Any]:
    """Solve one stage of the least-core / nucleolus via its compact (N+1)-row Dual LP.

    Primal LP:
        min_{x in R^N, eps in R}  eps
        s.t.  eq_rows @ x = eq_rhs
              sum_{i in S} x_i - eps <= c(S)   for all S in active_masks

    Dual LP (always N+1 rows, non-negative variables):
        min_{y >= 0, u+, u- >= 0}  sum_S c(S) y_S - eq_rhs^T (u+ - u-)
        s.t.  sum_S 1_S y_S - eq_rows^T (u+ - u-) = 0   (N rows)
              sum_S y_S = 1                             (1 row)
    Optimal dual multipliers pi = (x_1, ..., x_N, -eps) recover the exact primal optimum.
    """
    r = len(eq_rows)
    columns: list[list[float]] = []
    obj_costs: list[float] = []

    # Columns for y_S (S in active_masks)
    for mask in active_masks:
        col = [1.0 if (mask >> i) & 1 else 0.0 for i in range(n)]
        col.append(1.0)
        columns.append(col)
        obj_costs.append(costs[mask])

    # Columns for free equality multipliers u = u+ - u-
    for row_idx in range(r):
        row_vec = eq_rows[row_idx]
        col_pos = [-row_vec[i] for i in range(n)] + [0.0]
        col_neg = [row_vec[i] for i in range(n)] + [0.0]
        columns.append(col_pos)
        obj_costs.append(-eq_rhs[row_idx])
        columns.append(col_neg)
        obj_costs.append(eq_rhs[row_idx])

    rhs = [0.0] * n + [1.0]
    lp_res = _solve_lp_revised_simplex(columns, obj_costs, rhs)
    if lp_res["status"] != "optimal":
        raise RuntimeError(
            f"Least-core/nucleolus LP failed with status={lp_res['status']}"
        )

    duals: list[float] = lp_res["duals"]
    x_primal = duals[:n]
    epsilon = -duals[n]
    y_vals = lp_res["x"][: len(active_masks)]

    positive_masks = [active_masks[idx] for idx, val in enumerate(y_vals) if val > 1e-9]

    return {
        "x": x_primal,
        "epsilon": epsilon,
        "positive_masks": positive_masks,
        "iterations": lp_res["iterations"],
        "status": lp_res["status"],
        "primal_residual": lp_res["primal_residual"],
        "dual_residual": lp_res["dual_residual"],
    }


def _solve_least_core_and_nucleolus(
    n: int,
    costs: list[float],
    *,
    compute_nucleolus: bool,
) -> dict[str, Any]:
    """Compute exact least-core (Stage 1) and optionally exact lexicographic nucleolus."""
    full_mask = (1 << n) - 1
    if n == 1:
        x_single = [costs[1]]
        return {
            "least_core_allocation": x_single,
            "least_core_epsilon_eur": 0.0,
            "least_core_lp_diagnostics": {
                "status": "trivial",
                "iterations": 0,
                "primal_residual": 0.0,
                "dual_residual": 0.0,
            },
            "nucleolus_allocation": x_single[:] if compute_nucleolus else None,
            "nucleolus_stage_epsilons": [0.0] if compute_nucleolus else None,
            "nucleolus_stages_solved": 1 if compute_nucleolus else 0,
            "nucleolus_total_lp_iterations": 0,
        }

    eq_rows: list[list[float]] = [[1.0] * n]
    eq_rhs: list[float] = [costs[full_mask]]
    inv_sqrt_n = 1.0 / math.sqrt(n)
    ortho_basis: list[list[float]] = [[inv_sqrt_n] * n]

    active_masks = list(range(1, full_mask))

    # Stage 1: Exact Least-Core
    stage1 = _solve_stage_dual_lp(n, costs, eq_rows, eq_rhs, active_masks)
    least_core_x: list[float] = list(stage1["x"])
    least_core_eps = float(stage1["epsilon"])
    lc_diag = {
        "status": stage1["status"],
        "iterations": stage1["iterations"],
        "primal_residual": stage1["primal_residual"],
        "dual_residual": stage1["dual_residual"],
    }

    if not compute_nucleolus:
        return {
            "least_core_allocation": least_core_x,
            "least_core_epsilon_eur": least_core_eps,
            "least_core_lp_diagnostics": lc_diag,
            "nucleolus_allocation": None,
            "nucleolus_stage_epsilons": None,
            "nucleolus_stages_solved": 0,
            "nucleolus_total_lp_iterations": 0,
        }

    # Sequential lexicographic nucleolus (at most N - 1 stages total)
    stage_epsilons = [least_core_eps]
    total_lp_iters = int(stage1["iterations"])
    cur_stage = stage1

    while len(eq_rows) < n:
        cur_eps = float(cur_stage["epsilon"])
        added_any = False
        for mask in cur_stage["positive_masks"]:
            vec = [1.0 if (mask >> i) & 1 else 0.0 for i in range(n)]
            in_span, q_new = _vector_in_orthonormal_span(vec, ortho_basis)
            if not in_span:
                eq_rows.append(vec)
                eq_rhs.append(costs[mask] + cur_eps)
                ortho_basis.append(q_new)
                added_any = True
                if len(eq_rows) == n:
                    break

        if len(eq_rows) == n:
            break

        # Prune all coalitions whose incidence vector now lies in rowspace(eq_rows)
        next_active: list[int] = []
        for mask in active_masks:
            vec = [1.0 if (mask >> i) & 1 else 0.0 for i in range(n)]
            in_span, _ = _vector_in_orthonormal_span(vec, ortho_basis)
            if not in_span:
                next_active.append(mask)
        active_masks = next_active

        if not active_masks or not added_any:
            break

        cur_stage = _solve_stage_dual_lp(n, costs, eq_rows, eq_rhs, active_masks)
        stage_epsilons.append(float(cur_stage["epsilon"]))
        total_lp_iters += int(cur_stage["iterations"])

    if len(eq_rows) == n:
        nucleolus_x = _solve_dense_linear_system(eq_rows, eq_rhs)
    else:
        nucleolus_x = list(cur_stage["x"])

    return {
        "least_core_allocation": least_core_x,
        "least_core_epsilon_eur": least_core_eps,
        "least_core_lp_diagnostics": lc_diag,
        "nucleolus_allocation": nucleolus_x,
        "nucleolus_stage_epsilons": stage_epsilons,
        "nucleolus_stages_solved": len(stage_epsilons),
        "nucleolus_total_lp_iterations": total_lp_iters,
    }


# ---------------------------------------------------------------------------
# Public API functions (dict in / dict out)
# ---------------------------------------------------------------------------
def compute_distributional_fairness(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute distributional inequality, progressivity, and cross-subsidy metrics.

    Args:
        payload: Dict containing:
            - ``bills_eur`` (list[float]): Non-negative customer bills (EUR).
            - ``atkinson_epsilon`` (float, optional): Inequality aversion (> 0, default 0.5).
            - ``incomes_eur`` (list[float], optional): Positive household incomes (EUR)
              for Kakwani and Suits progressivity indices.
            - ``benchmark_bills_eur`` (list[float], optional): Cost-reflective reference
              bills (EUR) for cross-subsidy computation.
            - ``is_prosumer_flags`` (list[bool], optional): Cohort indicator per customer.

    Returns:
        Dict with Gini, Jain, Theil T, Atkinson A(eps), optional Kakwani/Suits indices,
        and optional prosumer-to-non-prosumer cross-subsidy metrics.
    """
    data = _require_mapping(payload, "payload")
    bills = _require_float_series(data.get("bills_eur"), "bills_eur", min_value=0.0)
    n = len(bills)
    atkinson_eps = _require_finite_float(
        data.get("atkinson_epsilon", _DEFAULT_ATKINSON_EPSILON),
        "atkinson_epsilon",
        min_value=0.0,
        strict_min=True,
    )

    total_bills = math.fsum(bills)
    mean_bill = total_bills / n

    result: dict[str, Any] = {
        "customer_count": n,
        "total_bills_eur": total_bills,
        "mean_bill_eur": mean_bill,
        "min_bill_eur": min(bills),
        "max_bill_eur": max(bills),
        "gini_coefficient": _gini_coefficient(bills),
        "jains_fairness_index": _jains_fairness_index(bills),
        "theil_t_index": _theil_t_index(bills),
        "atkinson_epsilon": atkinson_eps,
        "atkinson_index": _atkinson_index(bills, atkinson_eps),
        "income_gini": None,
        "bill_concentration_index": None,
        "kakwani_progressivity_index": None,
        "suits_progressivity_index": None,
        "cross_subsidy": None,
    }

    if "incomes_eur" in data and data["incomes_eur"] is not None:
        incomes = _require_float_series(
            data["incomes_eur"],
            "incomes_eur",
            expected_len=n,
            min_value=0.0,
            strict_min=True,
        )
        prog = _kakwani_and_suits_indices(bills, incomes)
        result.update(prog)

    has_bench = (
        "benchmark_bills_eur" in data and data["benchmark_bills_eur"] is not None
    )
    has_flags = "is_prosumer_flags" in data and data["is_prosumer_flags"] is not None
    if has_bench and has_flags:
        bench_bills = _require_float_series(
            data["benchmark_bills_eur"],
            "benchmark_bills_eur",
            expected_len=n,
            min_value=0.0,
        )
        raw_flags = data["is_prosumer_flags"]
        if not isinstance(raw_flags, (list, tuple)) or len(raw_flags) != n:
            raise ValueError(f"is_prosumer_flags must have length {n}")
        flags = [
            _require_bool(f, f"is_prosumer_flags[{i}]") for i, f in enumerate(raw_flags)
        ]
        result["cross_subsidy"] = _compute_cross_subsidy(bills, bench_bills, flags)
    elif has_bench or has_flags:
        raise ValueError(
            "benchmark_bills_eur and is_prosumer_flags must be provided together"
        )

    return result


def simulate_network_tariff(payload: dict[str, Any]) -> dict[str, Any]:
    """Simulate a revenue-adequate network tariff across heterogeneous customers.

    Args:
        payload: Dict containing:
            - ``customers`` (list[dict]): Customer profiles with ``load_kw`` (kW) and/or
              ``net_import_kw`` (kW), optional ``pv_generation_kw`` (kW), ``bess_net_kw``
              (kW), ``is_prosumer`` (bool), ``contracted_capacity_kw`` (kW),
              ``price_elasticity`` (> 0), ``marginal_cost_eur_per_kwh`` (EUR/kWh),
              ``annual_income_eur`` (EUR).
            - ``dso_revenue_requirement_eur`` (float): Target DSO revenue >= 0 (EUR).
            - ``tariff_type`` (str): One of ``volumetric_net``, ``volumetric_gross``,
              ``non_coincident_capacity``, ``coincident_peak_capacity``, ``two_part``,
              ``ramsey``.
            - ``dt_hours`` (float, optional): Interval duration in hours (default 1.0).
            - ``coincident_peak_top_k`` (int, optional): Number of feeder peak intervals
              (default 1).
            - ``use_bidirectional_peak`` (bool, optional): Use ``max(|net_load|)`` for
              non-coincident capacity (default False).
            - ``two_part_fixed_share`` (float, optional): Fixed share in [0, 1] for
              ``two_part`` (default 0.4).
            - ``fixed_charge_per_customer_eur`` (float, optional): Explicit per-customer
              fixed charge (EUR) for ``two_part`` (overrides ``two_part_fixed_share``).
            - ``two_part_residual_basis`` (str, optional): Residual tariff determinant
              for ``two_part`` (default ``volumetric_net``).
            - ``ramsey_mode`` (str, optional): ``harberger`` (default) or ``lerner``.
            - ``ramsey_volume_basis`` (str, optional): ``volumetric_net`` (default) or
              ``volumetric_gross``.
            - ``reference_price_eur_per_kwh`` (float, optional): Reference price for DWL.
            - ``atkinson_epsilon`` (float, optional): Atkinson parameter (default 0.5).

    Returns:
        Dict containing per-customer bills, unit rates, exact revenue-adequacy metrics,
        prosumer/non-prosumer cohort totals, Harberger deadweight loss, Ramsey KKT
        diagnostics (if applicable), and distributional fairness indices.
    """
    data = _require_mapping(payload, "payload")
    tariff_type = _require_non_empty_str(data.get("tariff_type"), "tariff_type")
    if tariff_type not in _VALID_TARIFF_TYPES:
        raise ValueError(
            f"Unsupported tariff_type {tariff_type!r}; "
            f"expected one of {_VALID_TARIFF_TYPES}"
        )

    r_dso = _require_finite_float(
        data.get("dso_revenue_requirement_eur"),
        "dso_revenue_requirement_eur",
        min_value=0.0,
    )
    dt_hours = _require_finite_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        min_value=0.0,
        strict_min=True,
    )
    use_bidirectional_peak = _require_bool(
        data.get("use_bidirectional_peak", False),
        "use_bidirectional_peak",
    )
    top_k = _require_int(
        data.get("coincident_peak_top_k", _DEFAULT_COINCIDENT_TOP_K),
        "coincident_peak_top_k",
        min_value=1,
    )
    atkinson_eps = _require_finite_float(
        data.get("atkinson_epsilon", _DEFAULT_ATKINSON_EPSILON),
        "atkinson_epsilon",
        min_value=0.0,
        strict_min=True,
    )

    customers = _parse_customers(
        data.get("customers"),
        dt_hours=dt_hours,
        use_bidirectional_peak=use_bidirectional_peak,
    )
    n = len(customers)

    cp_contrib_kw, peak_steps, feeder_peak_avg_kw = (
        _compute_coincident_peak_contributions(customers, top_k=top_k)
    )

    determinants_by_basis: dict[str, list[float]] = {
        "volumetric_net": [c["net_import_kwh"] for c in customers],
        "volumetric_gross": [c["gross_demand_kwh"] for c in customers],
        "non_coincident_capacity": [c["ncp_kw"] for c in customers],
        "coincident_peak_capacity": cp_contrib_kw,
    }
    rate_units_by_basis: dict[str, str] = {
        "volumetric_net": "EUR/kWh",
        "volumetric_gross": "EUR/kWh",
        "non_coincident_capacity": "EUR/kW",
        "coincident_peak_capacity": "EUR/kW",
    }

    fallback_applied = False
    fallback_reason: str | None = None
    unit_rate: float | None = None
    unit_rate_units: str | None = None
    fixed_charge_per_customer = 0.0
    ramsey_details: dict[str, Any] | None = None

    if tariff_type in determinants_by_basis:
        dets = determinants_by_basis[tariff_type]
        bills, unit_rate, fallback_applied, fallback_reason = _allocate_proportional(
            dets, r_dso
        )
        unit_rate_units = rate_units_by_basis[tariff_type]
    elif tariff_type == "two_part":
        residual_basis = _require_non_empty_str(
            data.get("two_part_residual_basis", _DEFAULT_TWO_PART_RESIDUAL_BASIS),
            "two_part_residual_basis",
        )
        if residual_basis not in _VALID_RESIDUAL_BASES:
            raise ValueError(
                f"Invalid two_part_residual_basis {residual_basis!r}; "
                f"expected one of {sorted(_VALID_RESIDUAL_BASES)}"
            )
        if (
            "fixed_charge_per_customer_eur" in data
            and data["fixed_charge_per_customer_eur"] is not None
        ):
            fixed_charge_per_customer = _require_finite_float(
                data["fixed_charge_per_customer_eur"],
                "fixed_charge_per_customer_eur",
                min_value=0.0,
            )
            fixed_total = fixed_charge_per_customer * n
            if fixed_total > r_dso + _revenue_tol(r_dso):
                raise ValueError(
                    f"Total fixed charges ({fixed_total:.4f} EUR) exceed "
                    f"dso_revenue_requirement_eur ({r_dso:.4f} EUR)"
                )
            residual_rev = max(0.0, r_dso - fixed_total)
        else:
            fixed_share = _require_finite_float(
                data.get("two_part_fixed_share", _DEFAULT_TWO_PART_FIXED_SHARE),
                "two_part_fixed_share",
                min_value=0.0,
                max_value=1.0,
            )
            fixed_total = r_dso * fixed_share
            fixed_charge_per_customer = fixed_total / n
            residual_rev = r_dso - fixed_total

        res_bills, unit_rate, fallback_applied, fallback_reason = (
            _allocate_proportional(determinants_by_basis[residual_basis], residual_rev)
        )
        unit_rate_units = rate_units_by_basis[residual_basis]
        bills = [fixed_charge_per_customer + rb for rb in res_bills]
        rem = r_dso - math.fsum(bills)
        if abs(rem) > 0.0:
            bill_sum = math.fsum(bills)
            if bill_sum > _ZERO_DETERMINANT_TOL:
                bills = [b + rem * (b / bill_sum) if b > 0.0 else 0.0 for b in bills]
    else:
        # tariff_type == "ramsey"
        ramsey_mode = _require_non_empty_str(
            data.get("ramsey_mode", _DEFAULT_RAMSEY_MODE),
            "ramsey_mode",
        )
        if ramsey_mode not in _VALID_RAMSEY_MODES:
            raise ValueError(
                f"Invalid ramsey_mode {ramsey_mode!r}; expected 'harberger' or 'lerner'"
            )
        vol_basis = _require_non_empty_str(
            data.get("ramsey_volume_basis", _DEFAULT_RAMSEY_VOLUME_BASIS),
            "ramsey_volume_basis",
        )
        if vol_basis not in _VALID_RAMSEY_VOLUME_BASES:
            raise ValueError(
                f"Invalid ramsey_volume_basis {vol_basis!r}; "
                "expected 'volumetric_net' or 'volumetric_gross'"
            )
        ref_price: float | None = None
        if (
            "reference_price_eur_per_kwh" in data
            and data["reference_price_eur_per_kwh"] is not None
        ):
            ref_price = _require_finite_float(
                data["reference_price_eur_per_kwh"],
                "reference_price_eur_per_kwh",
                min_value=0.0,
                strict_min=True,
            )
        ramsey_res = _solve_ramsey_pricing(
            volumes_kwh=determinants_by_basis[vol_basis],
            elasticities=[c["price_elasticity"] for c in customers],
            marginal_costs=[c["marginal_cost_eur_per_kwh"] for c in customers],
            revenue_target_eur=r_dso,
            ramsey_mode=ramsey_mode,
            reference_price_eur_per_kwh=ref_price,
        )
        bills = ramsey_res["bills_eur"]
        fallback_applied = bool(ramsey_res["fallback_applied"])
        fallback_reason = ramsey_res["fallback_reason"]
        unit_rate_units = "EUR/kWh"
        ramsey_details = {
            "ramsey_mode": ramsey_mode,
            "volume_basis": vol_basis,
            "ramsey_multiplier_lambda": ramsey_res["ramsey_multiplier_lambda"],
            "kkt_residual": ramsey_res["kkt_residual"],
            "bisection_lambda_diff": ramsey_res.get("bisection_lambda_diff", 0.0),
            "unit_prices_eur_per_kwh": {
                customers[i]["customer_id"]: ramsey_res["unit_prices_eur_per_kwh"][i]
                for i in range(n)
            },
            "uniform_volumetric_dwl_eur": ramsey_res["uniform_volumetric_dwl_eur"],
            "dwl_reduction_pct": ramsey_res["dwl_reduction_pct"],
            "reference_price_eur_per_kwh": ramsey_res["reference_price_eur_per_kwh"],
        }

    total_collected = math.fsum(bills)
    revenue_residual = abs(total_collected - r_dso)

    # Effective deadweight loss (EUR)
    if ramsey_details is not None:
        dwl_eur = float(ramsey_res["deadweight_loss_eur"])
    else:
        dwl_eur = _compute_harberger_dwl_for_bills(
            bills_eur=bills,
            volumes_kwh=[c["net_import_kwh"] for c in customers],
            elasticities=[c["price_elasticity"] for c in customers],
            marginal_costs=[c["marginal_cost_eur_per_kwh"] for c in customers],
            revenue_target_eur=r_dso,
        )

    # Cohort summaries
    prosumer_flags = [bool(c["is_prosumer"]) for c in customers]
    prosumer_total = math.fsum(b for b, flag in zip(bills, prosumer_flags) if flag)
    non_prosumer_total = math.fsum(
        b for b, flag in zip(bills, prosumer_flags) if not flag
    )
    prosumer_share_pct = (
        (prosumer_total / total_collected) * 100.0
        if total_collected > _ZERO_DETERMINANT_TOL
        else 0.0
    )
    non_prosumer_share_pct = (
        (non_prosumer_total / total_collected) * 100.0
        if total_collected > _ZERO_DETERMINANT_TOL
        else 0.0
    )

    # Distributional fairness
    fairness_input: dict[str, Any] = {
        "bills_eur": bills,
        "atkinson_epsilon": atkinson_eps,
    }
    incomes_raw = [c["annual_income_eur"] for c in customers]
    if all(inc is not None for inc in incomes_raw):
        fairness_input["incomes_eur"] = [
            float(inc) for inc in incomes_raw if inc is not None
        ]
    fairness = compute_distributional_fairness(fairness_input)

    customer_bills_list: list[dict[str, Any]] = []
    bills_by_id: dict[str, float] = {}
    for idx, cust in enumerate(customers):
        cid = str(cust["customer_id"])
        bill = bills[idx]
        bills_by_id[cid] = bill
        avg_rate = (
            bill / cust["net_import_kwh"]
            if cust["net_import_kwh"] > _ZERO_DETERMINANT_TOL
            else None
        )
        customer_bills_list.append(
            {
                "customer_id": cid,
                "is_prosumer": bool(cust["is_prosumer"]),
                "bill_eur": bill,
                "bill_share_pct": (
                    (bill / total_collected) * 100.0
                    if total_collected > _ZERO_DETERMINANT_TOL
                    else 0.0
                ),
                "effective_eur_per_net_kwh": avg_rate,
                "net_import_kwh": float(cust["net_import_kwh"]),
                "gross_demand_kwh": float(cust["gross_demand_kwh"]),
                "export_kwh": float(cust["export_kwh"]),
                "non_coincident_peak_kw": float(cust["ncp_kw"]),
                "coincident_peak_kw": float(cp_contrib_kw[idx]),
            }
        )

    return {
        "tariff_type": tariff_type,
        "dso_revenue_requirement_eur": r_dso,
        "total_collected_eur": total_collected,
        "revenue_residual_eur": revenue_residual,
        "revenue_adequate": revenue_residual < _revenue_tol(r_dso),
        "unit_rate": unit_rate,
        "unit_rate_units": unit_rate_units,
        "fixed_charge_per_customer_eur": fixed_charge_per_customer,
        "fallback_applied": fallback_applied,
        "fallback_reason": fallback_reason,
        "coincident_peak_steps": peak_steps,
        "feeder_peak_avg_kw": feeder_peak_avg_kw,
        "deadweight_loss_eur": dwl_eur,
        "prosumer_total_bill_eur": prosumer_total,
        "non_prosumer_total_bill_eur": non_prosumer_total,
        "prosumer_bill_share_pct": prosumer_share_pct,
        "non_prosumer_bill_share_pct": non_prosumer_share_pct,
        "bills_by_customer_id": bills_by_id,
        "customer_bills": customer_bills_list,
        "fairness": fairness,
        "ramsey_details": ramsey_details,
    }


def evaluate_core_stability(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate exact core stability for a proposed cost allocation in an N-player game.

    Args:
        payload: Dict containing:
            - ``player_ids`` (list[str]): Ordered unique player identifiers (1 <= N <= 12).
            - ``characteristic_costs`` (dict | list): Coalition cost function ``c(S)``
              with ``c(empty) = 0``.
            - ``allocation`` (dict[str, float] | list[float]): Proposed cost allocation
              vector (EUR).
            - ``tolerance_eur`` (float, optional): Core tolerance (default 1e-9 EUR).

    Returns:
        Dict with ``is_in_core``, ``efficiency_error_eur``, ``max_excess_eur``,
        ``min_excess_eur``, ``worst_coalition``, ``blocking_coalitions_count``, and
        ``individually_rational``.
    """
    data = _require_mapping(payload, "payload")
    raw_ids = data.get("player_ids")
    if not isinstance(raw_ids, (list, tuple)) or len(raw_ids) == 0:
        raise ValueError("player_ids must be a non-empty list of strings")
    player_ids = [
        _require_non_empty_str(pid, f"player_ids[{i}]") for i, pid in enumerate(raw_ids)
    ]
    if len(set(player_ids)) != len(player_ids):
        raise ValueError("player_ids must be unique")

    costs = _normalize_characteristic_costs(
        player_ids, data.get("characteristic_costs")
    )
    tol = _require_finite_float(
        data.get("tolerance_eur", _CORE_TOL_EUR),
        "tolerance_eur",
        min_value=0.0,
    )

    raw_alloc = data.get("allocation")
    if isinstance(raw_alloc, dict):
        allocation = [
            _require_finite_float(raw_alloc.get(pid), f"allocation[{pid!r}]")
            for pid in player_ids
        ]
    else:
        allocation = _require_float_series(
            raw_alloc, "allocation", expected_len=len(player_ids)
        )

    return _evaluate_core_for_allocation(player_ids, costs, allocation, tol=tol)


def solve_cooperative_cost_allocation(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve cooperative game-theoretic cost allocation (Shapley, least-core, nucleolus).

    Args:
        payload: Dict containing EITHER:
            - ``player_ids`` (list[str]) + ``characteristic_costs`` (dict | list) for a
              direct characteristic cost game ``c(S)`` (1 <= N <= 12), OR
            - ``customers`` (list[dict]) to build ``c(S)`` from customer profiles with
              optional ``dt_hours`` (h), ``capacity_rate_eur_per_kw`` (EUR/kW),
              ``import_rate_eur_per_kwh`` (EUR/kWh), ``export_credit_eur_per_kwh``
              (EUR/kWh), ``fixed_coalition_cost_eur`` (EUR), ``coincident_peak_top_k``,
              and ``scale_to_revenue_requirement_eur`` (EUR).
          Plus optional:
            - ``compute_nucleolus`` (bool, default True): Also compute exact lexicographic
              nucleolus beyond Stage-1 least-core.
            - ``evaluate_allocations`` (dict[str, dict[str, float] | list[float]],
              optional): Additional named allocations to test for core stability.

    Returns:
        Dict with ``player_ids``, ``grand_coalition_cost_eur``,
        ``standalone_total_cost_eur``, ``cooperation_savings_eur``,
        ``characteristic_costs_by_mask``, ``shapley``, ``least_core``, ``nucleolus``,
        ``core_is_nonempty``, and ``evaluated_allocations``.
    """
    data = _require_mapping(payload, "payload")
    compute_nucleolus = _require_bool(
        data.get("compute_nucleolus", True), "compute_nucleolus"
    )

    has_direct = (
        "characteristic_costs" in data and data["characteristic_costs"] is not None
    )
    has_customers = "customers" in data and data["customers"] is not None

    if not has_direct and not has_customers:
        raise ValueError(
            "Provide either ('player_ids' and 'characteristic_costs') or 'customers'"
        )
    if has_direct and has_customers:
        raise ValueError(
            "Provide either 'characteristic_costs' or 'customers', not both"
        )

    if has_direct:
        raw_ids = data.get("player_ids")
        if not isinstance(raw_ids, (list, tuple)) or len(raw_ids) == 0:
            raise ValueError("player_ids must be a non-empty list of strings")
        player_ids = [
            _require_non_empty_str(pid, f"player_ids[{i}]")
            for i, pid in enumerate(raw_ids)
        ]
        if len(set(player_ids)) != len(player_ids):
            raise ValueError("player_ids must be unique")
        costs = _normalize_characteristic_costs(
            player_ids, data["characteristic_costs"]
        )
    else:
        dt_hours = _require_finite_float(
            data.get("dt_hours", _DEFAULT_DT_HOURS),
            "dt_hours",
            min_value=0.0,
            strict_min=True,
        )
        customers = _parse_customers(data["customers"], dt_hours=dt_hours)
        player_ids = [str(c["customer_id"]) for c in customers]
        cap_rate = _require_finite_float(
            data.get("capacity_rate_eur_per_kw", _DEFAULT_CAPACITY_RATE_EUR_PER_KW),
            "capacity_rate_eur_per_kw",
            min_value=0.0,
        )
        imp_rate = _require_finite_float(
            data.get("import_rate_eur_per_kwh", _DEFAULT_IMPORT_RATE_EUR_PER_KWH),
            "import_rate_eur_per_kwh",
            min_value=0.0,
        )
        exp_credit = _require_finite_float(
            data.get("export_credit_eur_per_kwh", _DEFAULT_EXPORT_CREDIT_EUR_PER_KWH),
            "export_credit_eur_per_kwh",
            min_value=0.0,
        )
        fixed_cost = _require_finite_float(
            data.get("fixed_coalition_cost_eur", _DEFAULT_FIXED_COALITION_COST_EUR),
            "fixed_coalition_cost_eur",
            min_value=0.0,
        )
        top_k = _require_int(
            data.get("coincident_peak_top_k", _DEFAULT_COINCIDENT_TOP_K),
            "coincident_peak_top_k",
            min_value=1,
        )
        scale_target: float | None = None
        if (
            "scale_to_revenue_requirement_eur" in data
            and data["scale_to_revenue_requirement_eur"] is not None
        ):
            scale_target = _require_finite_float(
                data["scale_to_revenue_requirement_eur"],
                "scale_to_revenue_requirement_eur",
                min_value=0.0,
            )
        costs = _build_characteristic_costs_from_customers(
            customers,
            dt_hours=dt_hours,
            capacity_rate_eur_per_kw=cap_rate,
            import_rate_eur_per_kwh=imp_rate,
            export_credit_eur_per_kwh=exp_credit,
            fixed_coalition_cost_eur=fixed_cost,
            coincident_peak_top_k=top_k,
            scale_to_revenue_requirement_eur=scale_target,
        )

    n = len(player_ids)
    full_mask = (1 << n) - 1
    grand_cost = costs[full_mask]
    standalone_total = math.fsum(costs[1 << i] for i in range(n))
    cooperation_savings = standalone_total - grand_cost

    # Exact Shapley value
    shapley_vec = _compute_shapley_values(n, costs)
    shapley_core = _evaluate_core_for_allocation(player_ids, costs, shapley_vec)

    # Exact Least-Core & optional Nucleolus
    lp_sol = _solve_least_core_and_nucleolus(
        n, costs, compute_nucleolus=compute_nucleolus
    )
    lc_vec: list[float] = lp_sol["least_core_allocation"]
    lc_eps = float(lp_sol["least_core_epsilon_eur"])
    lc_core = _evaluate_core_for_allocation(player_ids, costs, lc_vec)

    nucleolus_block: dict[str, Any] | None = None
    if compute_nucleolus and lp_sol["nucleolus_allocation"] is not None:
        nuc_vec: list[float] = lp_sol["nucleolus_allocation"]
        nuc_core = _evaluate_core_for_allocation(player_ids, costs, nuc_vec)
        nucleolus_block = {
            "allocation_eur": {player_ids[i]: nuc_vec[i] for i in range(n)},
            "allocation_vector": nuc_vec,
            "stage_epsilons_eur": lp_sol["nucleolus_stage_epsilons"],
            "stages_solved": lp_sol["nucleolus_stages_solved"],
            "total_lp_iterations": lp_sol["nucleolus_total_lp_iterations"],
            "core_stability": nuc_core,
        }

    # Optional core stability evaluation of caller-provided allocations
    evaluated: dict[str, Any] = {}
    if "evaluate_allocations" in data and data["evaluate_allocations"] is not None:
        raw_evals = _require_mapping(
            data["evaluate_allocations"], "evaluate_allocations"
        )
        for label, raw_alloc in raw_evals.items():
            label_str = _require_non_empty_str(label, "evaluate_allocations key")
            if isinstance(raw_alloc, dict):
                vec = [
                    _require_finite_float(
                        raw_alloc.get(pid),
                        f"evaluate_allocations[{label_str!r}][{pid!r}]",
                    )
                    for pid in player_ids
                ]
            else:
                vec = _require_float_series(
                    raw_alloc,
                    f"evaluate_allocations[{label_str!r}]",
                    expected_len=n,
                )
            evaluated[label_str] = _evaluate_core_for_allocation(player_ids, costs, vec)

    return {
        "player_ids": player_ids,
        "player_count": n,
        "coalition_count": 1 << n,
        "grand_coalition_cost_eur": grand_cost,
        "standalone_total_cost_eur": standalone_total,
        "cooperation_savings_eur": cooperation_savings,
        "characteristic_costs_by_mask": {mask: c for mask, c in enumerate(costs)},
        "core_is_nonempty": lc_eps <= _CORE_TOL_EUR,
        "shapley": {
            "allocation_eur": {player_ids[i]: shapley_vec[i] for i in range(n)},
            "allocation_vector": shapley_vec,
            "core_stability": shapley_core,
        },
        "least_core": {
            "allocation_eur": {player_ids[i]: lc_vec[i] for i in range(n)},
            "allocation_vector": lc_vec,
            "epsilon_eur": lc_eps,
            "lp_diagnostics": lp_sol["least_core_lp_diagnostics"],
            "core_stability": lc_core,
        },
        "nucleolus": nucleolus_block,
        "evaluated_allocations": evaluated,
    }


def _compute_pareto_frontier(
    scorecard: list[dict[str, Any]],
    objective_keys: list[str],
) -> tuple[list[str], list[str]]:
    """Identify non-dominated tariffs (minimization on all *objective_keys*)."""
    tol = 1e-12
    frontier: list[str] = []
    dominated: list[str] = []

    for i, row_i in enumerate(scorecard):
        name_i = str(row_i["tariff_type"])
        is_dominated = False
        for j, row_j in enumerate(scorecard):
            if i == j:
                continue
            no_worse = all(
                float(row_j[k]) <= float(row_i[k]) + tol for k in objective_keys
            )
            strictly_better = any(
                float(row_j[k]) < float(row_i[k]) - tol for k in objective_keys
            )
            if no_worse and strictly_better:
                is_dominated = True
                break
        if is_dominated:
            dominated.append(name_i)
        else:
            frontier.append(name_i)

    return frontier, dominated


def simulate_tariff_fairness_comparison(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare multiple revenue-adequate network tariffs with fairness and Pareto analysis.

    Args:
        payload: Dict containing:
            - ``customers`` (list[dict]): Customer/prosumer load profiles.
            - ``dso_revenue_requirement_eur`` (float): Target DSO revenue >= 0 (EUR).
            - ``tariff_types`` (list[str], optional): Subset of tariff types to compare
              (defaults to all 6 structures).
            - ``benchmark_tariff`` (str, optional): Cost-reflective reference tariff for
              cross-subsidy quantification (default ``coincident_peak_capacity``).
            - ``include_cooperative_allocation`` (bool, optional): Compute exact Shapley,
              least-core, and nucleolus cost allocation (requires ``N <= 12``, default False).
            - ``cooperative_params`` (dict, optional): Parameters for coalition cost game
              (``capacity_rate_eur_per_kw``, ``import_rate_eur_per_kwh``,
              ``export_credit_eur_per_kwh``, ``fixed_coalition_cost_eur``,
              ``compute_nucleolus``).
            - Plus any optional tariff configuration keys accepted by
              ``simulate_network_tariff``.

    Returns:
        Dict with ``dso_revenue_requirement_eur``, ``benchmark_tariff``, ``tariffs``
        (per-tariff results with cross-subsidy attached), ``scorecard``,
        ``pareto_objectives``, ``pareto_frontier``, ``dominated_tariffs``,
        ``all_revenue_adequate``, and optional ``cooperative_allocation``.
    """
    data = _require_mapping(payload, "payload")
    r_dso = _require_finite_float(
        data.get("dso_revenue_requirement_eur"),
        "dso_revenue_requirement_eur",
        min_value=0.0,
    )
    dt_hours = _require_finite_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        min_value=0.0,
        strict_min=True,
    )
    benchmark_tariff = _require_non_empty_str(
        data.get("benchmark_tariff", _DEFAULT_BENCHMARK_TARIFF),
        "benchmark_tariff",
    )
    if benchmark_tariff not in _VALID_TARIFF_TYPES:
        raise ValueError(
            f"Invalid benchmark_tariff {benchmark_tariff!r}; "
            f"expected one of {_VALID_TARIFF_TYPES}"
        )

    raw_types = data.get("tariff_types")
    if raw_types is None:
        tariff_types = list(_VALID_TARIFF_TYPES)
    else:
        if not isinstance(raw_types, (list, tuple)) or len(raw_types) == 0:
            raise ValueError("tariff_types must be a non-empty list of tariff names")
        tariff_types = []
        for idx, t_name in enumerate(raw_types):
            ts = _require_non_empty_str(t_name, f"tariff_types[{idx}]")
            if ts not in _VALID_TARIFF_TYPES:
                raise ValueError(f"Unsupported tariff_type {ts!r}")
            if ts not in tariff_types:
                tariff_types.append(ts)

    include_coop = _require_bool(
        data.get("include_cooperative_allocation", False),
        "include_cooperative_allocation",
    )

    # Validate customers once so we have ordered IDs and prosumer flags
    use_bidirectional_peak = _require_bool(
        data.get("use_bidirectional_peak", False),
        "use_bidirectional_peak",
    )
    parsed_customers = _parse_customers(
        data.get("customers"),
        dt_hours=dt_hours,
        use_bidirectional_peak=use_bidirectional_peak,
    )
    customer_ids = [str(c["customer_id"]) for c in parsed_customers]
    prosumer_flags = [bool(c["is_prosumer"]) for c in parsed_customers]
    has_incomes = all(c["annual_income_eur"] is not None for c in parsed_customers)

    # Shared tariff parameters forwarded without mutating caller payload
    shared_keys = (
        "customers",
        "dso_revenue_requirement_eur",
        "dt_hours",
        "coincident_peak_top_k",
        "use_bidirectional_peak",
        "two_part_fixed_share",
        "fixed_charge_per_customer_eur",
        "two_part_residual_basis",
        "ramsey_mode",
        "ramsey_volume_basis",
        "reference_price_eur_per_kwh",
        "atkinson_epsilon",
    )

    def _run_one(t_type: str) -> dict[str, Any]:
        sub_payload = {k: data[k] for k in shared_keys if k in data}
        sub_payload["tariff_type"] = t_type
        return simulate_network_tariff(sub_payload)

    tariff_results: dict[str, dict[str, Any]] = {}
    for t_type in tariff_types:
        tariff_results[t_type] = _run_one(t_type)

    if benchmark_tariff in tariff_results:
        bench_result = tariff_results[benchmark_tariff]
    else:
        bench_result = _run_one(benchmark_tariff)

    bench_bills = [
        float(bench_result["bills_by_customer_id"][cid]) for cid in customer_ids
    ]

    # Optional cooperative game-theoretic benchmark & core evaluation
    coop_result: dict[str, Any] | None = None
    if include_coop:
        coop_cfg = _require_mapping(
            data.get("cooperative_params", {}), "cooperative_params"
        )
        eval_allocs = {
            t_type: [
                float(tariff_results[t_type]["bills_by_customer_id"][cid])
                for cid in customer_ids
            ]
            for t_type in tariff_types
        }
        coop_payload: dict[str, Any] = {
            "customers": data["customers"],
            "dt_hours": dt_hours,
            "coincident_peak_top_k": data.get(
                "coincident_peak_top_k", _DEFAULT_COINCIDENT_TOP_K
            ),
            "scale_to_revenue_requirement_eur": r_dso,
            "evaluate_allocations": eval_allocs,
        }
        for key in (
            "capacity_rate_eur_per_kw",
            "import_rate_eur_per_kwh",
            "export_credit_eur_per_kwh",
            "fixed_coalition_cost_eur",
            "compute_nucleolus",
        ):
            if key in coop_cfg:
                coop_payload[key] = coop_cfg[key]
        coop_result = solve_cooperative_cost_allocation(coop_payload)

    # Attach cross-subsidy and build Pareto scorecard
    scorecard: list[dict[str, Any]] = []
    for t_type in tariff_types:
        res = tariff_results[t_type]
        t_bills = [float(res["bills_by_customer_id"][cid]) for cid in customer_ids]
        cs = _compute_cross_subsidy(t_bills, bench_bills, prosumer_flags)
        res["cross_subsidy"] = cs
        res["fairness"]["cross_subsidy"] = cs

        kakwani = res["fairness"]["kakwani_progressivity_index"]
        suits = res["fairness"]["suits_progressivity_index"]
        row: dict[str, Any] = {
            "tariff_type": t_type,
            "revenue_adequate": bool(res["revenue_adequate"]),
            "revenue_residual_eur": float(res["revenue_residual_eur"]),
            "gini_coefficient": float(res["fairness"]["gini_coefficient"]),
            "jains_fairness_index": float(res["fairness"]["jains_fairness_index"]),
            "theil_t_index": float(res["fairness"]["theil_t_index"]),
            "atkinson_index": float(res["fairness"]["atkinson_index"]),
            "kakwani_progressivity_index": kakwani,
            "suits_progressivity_index": suits,
            "regressivity_penalty": (
                max(0.0, -float(kakwani)) if kakwani is not None else 0.0
            ),
            "cross_subsidy_to_prosumers_eur": float(
                cs["cross_subsidy_to_prosumers_eur"]
            ),
            "abs_cross_subsidy_eur": abs(float(cs["cross_subsidy_to_prosumers_eur"])),
            "cross_subsidy_pct_of_dso_revenue": float(
                cs["cross_subsidy_pct_of_dso_revenue"]
            ),
            "deadweight_loss_eur": float(res["deadweight_loss_eur"]),
            "core_excess_penalty_eur": 0.0,
            "is_in_core": None,
        }
        if coop_result is not None:
            core_eval = coop_result["evaluated_allocations"][t_type]
            row["core_excess_penalty_eur"] = max(
                0.0, float(core_eval["max_excess_eur"])
            )
            row["is_in_core"] = bool(core_eval["is_in_core"])
        scorecard.append(row)

    pareto_objectives = [
        "abs_cross_subsidy_eur",
        "gini_coefficient",
        "deadweight_loss_eur",
    ]
    if has_incomes:
        pareto_objectives.append("regressivity_penalty")
    if coop_result is not None:
        pareto_objectives.append("core_excess_penalty_eur")

    pareto_frontier, dominated_tariffs = _compute_pareto_frontier(
        scorecard, pareto_objectives
    )
    for row in scorecard:
        row["is_pareto_optimal"] = row["tariff_type"] in pareto_frontier

    return {
        "dso_revenue_requirement_eur": r_dso,
        "benchmark_tariff": benchmark_tariff,
        "all_revenue_adequate": all(
            bool(tariff_results[t]["revenue_adequate"]) for t in tariff_types
        ),
        "tariffs": tariff_results,
        "scorecard": scorecard,
        "pareto_objectives": pareto_objectives,
        "pareto_frontier": pareto_frontier,
        "dominated_tariffs": dominated_tariffs,
        "cooperative_allocation": coop_result,
    }
