"""KPI calculations for native TROEF-style LEC runs."""

from __future__ import annotations

from app.services.calculations.troef_lec_solver import LECDispatchResult


def _safe_ratio(numerator: float, denominator: float) -> float:
    if denominator <= 0:
        return 0.0
    return max(0.0, min(1.0, numerator / denominator))


def compute_lec_kpis(result: LECDispatchResult) -> dict[str, float | int]:
    total_p_sc = sum(result.p_sc)
    total_pv = sum(result.lec_pv_actual)
    total_demand = sum(result.lec_pd_actual)
    total_charge = sum(result.lec_pess_ch_sum)
    total_discharge = sum(result.lec_pess_dis_sum)
    total_battery_cycle_capacity = sum(
        cap * cycle
        for cap, cycle in zip(
            result.battery_capacity_kwh_by_bus,
            result.e_cycle_by_bus,
            strict=False,
        )
    )

    cost = sum(
        dt * price * (imp - exp)
        for dt, price, imp, exp in zip(
            result.delta_t_hours,
            result.prices_eur_kwh,
            result.ps_imp,
            result.ps_exp,
            strict=False,
        )
    )
    co2 = sum(
        dt * factor * imp
        for dt, factor, imp in zip(
            result.delta_t_hours,
            result.co2_factor_kg_kwh,
            result.ps_imp,
            strict=False,
        )
    )

    net_original = [
        abs(demand - pv)
        for demand, pv in zip(result.lec_pd_ori, result.lec_pv_ori, strict=False)
    ]
    actual_exchange = [
        imp + exp for imp, exp in zip(result.ps_imp, result.ps_exp, strict=False)
    ]
    peak_count = sum(1 for value in actual_exchange if value > result.ps_limit_kw)
    peak_count_ori = sum(1 for value in net_original if value > result.ps_limit_kw)
    peak_kwh = sum(
        max(0.0, value - result.ps_limit_kw) * dt
        for value, dt in zip(actual_exchange, result.delta_t_hours, strict=False)
    )
    peak_kwh_ori = sum(
        max(0.0, value - result.ps_limit_kw) * dt
        for value, dt in zip(net_original, result.delta_t_hours, strict=False)
    )

    bess_used = _safe_ratio(
        total_charge + total_discharge,
        total_battery_cycle_capacity,
    )

    return {
        "sc": round(_safe_ratio(total_p_sc, total_pv), 4),
        "ss": round(_safe_ratio(total_p_sc, total_demand), 4),
        "bess": round(bess_used, 4),
        "fp": round(max(0.0, 1.0 - bess_used), 4),
        "cap": round(sum(result.battery_capacity_kwh_by_bus), 4),
        "cost": round(cost, 2),
        "co2": round(co2, 2),
        "peak_count": peak_count,
        "peak_count_ori": peak_count_ori,
        "peak_delta": peak_count_ori - peak_count,
        "peak_kwh": round(peak_kwh, 4),
        "peak_kwh_ori": round(peak_kwh_ori, 4),
        "peak_kwh_delta": round(peak_kwh_ori - peak_kwh, 4),
    }
