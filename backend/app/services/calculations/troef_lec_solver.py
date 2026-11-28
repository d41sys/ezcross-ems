"""Native MVP solver for TROEF-style Local Energy Community dispatch."""

from __future__ import annotations

from dataclasses import dataclass

from app.services.calculations.troef_lec_profile import LECProfile


@dataclass(frozen=True)
class LECTopologyRow:
    bus: int
    name: str
    ps_limit_kw: float
    ph_limit_kw: float
    soc_ini_pct: float
    soc_max_pct: float
    soc_min_pct: float
    pess_limit_kw: float
    battery_capacity_kwh: float
    e_cycle: float
    pess_ramp_kw: float
    eff_ch_pct: float
    eff_dis_pct: float


@dataclass(frozen=True)
class LECDispatchResult:
    ps_imp: list[float]
    ps_exp: list[float]
    ph_by_bus: list[list[float]]
    lec_pv_ori: list[float]
    lec_pv_actual: list[float]
    lec_pd_ori: list[float]
    lec_pd_actual: list[float]
    lec_pess_ch_sum: list[float]
    lec_pess_dis_sum: list[float]
    lec_pess_sum: list[float]
    p_sc: list[float]
    house_pv_ori: list[list[float]]
    house_pv_actual: list[list[float]]
    house_pd_ori: list[list[float]]
    house_pd_actual: list[list[float]]
    pess_ch_by_bus: list[list[float]]
    pess_dis_by_bus: list[list[float]]
    soc_by_bus: list[list[float]]
    pess_by_bus: list[list[float]]
    alpha: list[list[float]]
    beta: list[list[float]]
    prices_eur_kwh: list[float]
    co2_factor_kg_kwh: list[float]
    delta_t_hours: list[float]
    ps_limit_kw: float
    battery_capacity_kwh_by_bus: list[float]
    e_cycle_by_bus: list[float]


def _pct(value: float) -> float:
    return value / 100.0 if value > 1.0 else value


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _round_series(values: list[float]) -> list[float]:
    return [round(value, 4) for value in values]


def _topology_for_bus(topology: list[LECTopologyRow], index: int) -> LECTopologyRow:
    if index < len(topology):
        return topology[index]
    fallback_ps_limit = topology[0].ps_limit_kw if topology else 0.0
    return LECTopologyRow(
        bus=index + 1,
        name=f"Bus {index + 1}",
        ps_limit_kw=fallback_ps_limit,
        ph_limit_kw=fallback_ps_limit,
        soc_ini_pct=50.0,
        soc_max_pct=90.0,
        soc_min_pct=10.0,
        pess_limit_kw=0.0,
        battery_capacity_kwh=0.0,
        e_cycle=0.0,
        pess_ramp_kw=0.0,
        eff_ch_pct=95.0,
        eff_dis_pct=95.0,
    )


def solve_lec_dispatch(
    profile: LECProfile,
    topology: list[LECTopologyRow],
    *,
    ps_limit_scale: float = 1.0,
    pv_scale: float = 1.0,
    pd_scale: float = 1.0,
    ec_scale: float = 1.0,
    pess_limit_scale: float = 1.0,
    pess_ramp_scale: float = 1.0,
    ratio_bess_used: float = 1.0,
) -> LECDispatchResult:
    """Solve hourly LEC dispatch with TROEF-compatible deterministic rules."""
    if not profile.demand_by_bus:
        raise ValueError("LEC profile must include at least one bus")

    bus_count = len(profile.demand_by_bus)
    horizon = len(profile.demand_by_bus[0])
    ps_limit = (topology[0].ps_limit_kw if topology else 0.0) * ps_limit_scale

    house_pv_ori = [[value * pv_scale for value in row] for row in profile.pv_by_bus]
    house_pd_ori = [
        [value * pd_scale for value in row] for row in profile.demand_by_bus
    ]
    house_pv_actual = [row.copy() for row in house_pv_ori]
    house_pd_actual = [row.copy() for row in house_pd_ori]
    alpha = [[1.0] * horizon for _ in range(bus_count)]
    beta = [[1.0] * horizon for _ in range(bus_count)]

    pess_ch_by_bus = [[0.0] * horizon for _ in range(bus_count)]
    pess_dis_by_bus = [[0.0] * horizon for _ in range(bus_count)]
    pess_by_bus = [[0.0] * horizon for _ in range(bus_count)]
    soc_by_bus = [[0.0] * horizon for _ in range(bus_count)]
    ph_by_bus = [[0.0] * horizon for _ in range(bus_count)]

    soc_kwh = []
    cycle_budget = []
    cycle_used = []
    for idx in range(bus_count):
        row = _topology_for_bus(topology, idx)
        capacity = row.battery_capacity_kwh * ec_scale
        soc = _pct(row.soc_ini_pct) * capacity
        soc_kwh.append(soc)
        cycle_budget.append(max(0.0, capacity * row.e_cycle * ratio_bess_used))
        cycle_used.append(0.0)

    ps_imp: list[float] = []
    ps_exp: list[float] = []
    lec_pess_ch_sum: list[float] = []
    lec_pess_dis_sum: list[float] = []
    lec_pess_sum: list[float] = []

    for hour in range(horizon):
        for idx in range(bus_count):
            row = _topology_for_bus(topology, idx)
            capacity = row.battery_capacity_kwh * ec_scale
            p_limit = row.pess_limit_kw * pess_limit_scale
            ramp_limit = row.pess_ramp_kw * pess_ramp_scale
            if ramp_limit > 0:
                p_limit = min(p_limit, ramp_limit)
            eff_ch = max(_pct(row.eff_ch_pct), 0.0001)
            eff_dis = max(_pct(row.eff_dis_pct), 0.0001)
            soc_min = _pct(row.soc_min_pct) * capacity
            soc_max = _pct(row.soc_max_pct) * capacity
            net = house_pd_actual[idx][hour] - house_pv_actual[idx][hour]

            if capacity > 0 and p_limit > 0 and net < 0:
                cycle_room = max(0.0, cycle_budget[idx] - cycle_used[idx])
                charge = min(
                    -net,
                    p_limit,
                    (soc_max - soc_kwh[idx]) / eff_ch,
                    cycle_room,
                )
                charge = max(0.0, charge)
                pess_ch_by_bus[idx][hour] = charge
                pess_by_bus[idx][hour] = charge
                soc_kwh[idx] += charge * eff_ch
                cycle_used[idx] += charge
                net += charge
            elif capacity > 0 and p_limit > 0 and net > 0:
                cycle_room = max(0.0, cycle_budget[idx] - cycle_used[idx])
                discharge = min(
                    net,
                    p_limit,
                    (soc_kwh[idx] - soc_min) * eff_dis,
                    cycle_room,
                )
                discharge = max(0.0, discharge)
                pess_dis_by_bus[idx][hour] = discharge
                pess_by_bus[idx][hour] = -discharge
                soc_kwh[idx] -= discharge / eff_dis
                cycle_used[idx] += discharge
                net -= discharge

            soc_kwh[idx] = (
                _clamp(soc_kwh[idx], soc_min, soc_max) if capacity > 0 else 0.0
            )
            soc_by_bus[idx][hour] = (
                (soc_kwh[idx] / capacity * 100.0) if capacity > 0 else 0.0
            )
            ph_by_bus[idx][hour] = _clamp(net, -row.ph_limit_kw, row.ph_limit_kw)

        total_exchange = sum(ph_by_bus[idx][hour] for idx in range(bus_count))
        if total_exchange >= 0:
            ps_imp.append(min(total_exchange, ps_limit))
            ps_exp.append(0.0)
        else:
            ps_imp.append(0.0)
            ps_exp.append(min(-total_exchange, ps_limit))

        lec_pess_ch_sum.append(
            sum(pess_ch_by_bus[idx][hour] for idx in range(bus_count))
        )
        lec_pess_dis_sum.append(
            sum(pess_dis_by_bus[idx][hour] for idx in range(bus_count))
        )
        lec_pess_sum.append(sum(pess_by_bus[idx][hour] for idx in range(bus_count)))

    lec_pv_ori = [
        sum(house_pv_ori[idx][hour] for idx in range(bus_count))
        for hour in range(horizon)
    ]
    lec_pd_ori = [
        sum(house_pd_ori[idx][hour] for idx in range(bus_count))
        for hour in range(horizon)
    ]
    lec_pv_actual = [
        sum(house_pv_actual[idx][hour] for idx in range(bus_count))
        for hour in range(horizon)
    ]
    lec_pd_actual = [
        sum(house_pd_actual[idx][hour] for idx in range(bus_count))
        for hour in range(horizon)
    ]
    p_sc = [
        max(0.0, min(lec_pd_actual[hour] + lec_pess_sum[hour], lec_pv_actual[hour]))
        for hour in range(horizon)
    ]

    return LECDispatchResult(
        ps_imp=_round_series(ps_imp),
        ps_exp=_round_series(ps_exp),
        ph_by_bus=[_round_series(row) for row in ph_by_bus],
        lec_pv_ori=_round_series(lec_pv_ori),
        lec_pv_actual=_round_series(lec_pv_actual),
        lec_pd_ori=_round_series(lec_pd_ori),
        lec_pd_actual=_round_series(lec_pd_actual),
        lec_pess_ch_sum=_round_series(lec_pess_ch_sum),
        lec_pess_dis_sum=_round_series(lec_pess_dis_sum),
        lec_pess_sum=_round_series(lec_pess_sum),
        p_sc=_round_series(p_sc),
        house_pv_ori=[_round_series(row) for row in house_pv_ori],
        house_pv_actual=[_round_series(row) for row in house_pv_actual],
        house_pd_ori=[_round_series(row) for row in house_pd_ori],
        house_pd_actual=[_round_series(row) for row in house_pd_actual],
        pess_ch_by_bus=[_round_series(row) for row in pess_ch_by_bus],
        pess_dis_by_bus=[_round_series(row) for row in pess_dis_by_bus],
        soc_by_bus=[_round_series(row) for row in soc_by_bus],
        pess_by_bus=[_round_series(row) for row in pess_by_bus],
        alpha=alpha,
        beta=beta,
        prices_eur_kwh=_round_series(profile.prices_eur_kwh),
        co2_factor_kg_kwh=_round_series(profile.co2_factor_kg_kwh),
        delta_t_hours=profile.delta_t_hours,
        ps_limit_kw=round(ps_limit, 4),
        battery_capacity_kwh_by_bus=[
            round(_topology_for_bus(topology, idx).battery_capacity_kwh * ec_scale, 4)
            for idx in range(bus_count)
        ],
        e_cycle_by_bus=[
            _topology_for_bus(topology, idx).e_cycle for idx in range(bus_count)
        ],
    )
