"""Native MVP solver for TROEF-style Local Energy Community dispatch."""

from __future__ import annotations

import math
import numbers
from collections.abc import Sequence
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


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _round_clean(value: float, ndigits: int = 4) -> float:
    if not math.isfinite(value):
        raise ValueError(f"Computed value must be finite, got {value!r}")
    return _clean_zero(round(value, ndigits))


def _coerce_finite_float(
    value: object,
    name: str,
    *,
    allow_negative: bool = True,
    strictly_positive: bool = False,
) -> float:
    if (
        isinstance(value, bool)
        or type(value).__name__ == "bool_"
        or not isinstance(value, numbers.Real)
    ):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite real number") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and numeric <= 0.0:
        raise ValueError(f"{name} must be strictly positive, got {numeric!r}")
    if not allow_negative and numeric < 0.0:
        raise ValueError(f"{name} must be non-negative, got {numeric!r}")
    return _clean_zero(numeric)


def _coerce_int(value: object, name: str) -> int:
    if (
        isinstance(value, bool)
        or type(value).__name__ == "bool_"
        or not isinstance(value, numbers.Integral)
    ):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return int(value)


def _require_sequence(values: object, name: str) -> Sequence[object]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a sequence")
    return values


def _pct(value: object, name: str = "percentage") -> float:
    numeric = _coerce_finite_float(value, name, allow_negative=False)
    if numeric > 100.0:
        raise ValueError(f"{name} must be in [0, 100], got {numeric!r}")
    return _clean_zero(numeric / 100.0 if numeric > 1.0 else numeric)


def _pct_positive(value: object, name: str) -> float:
    numeric = _coerce_finite_float(value, name, strictly_positive=True)
    if numeric > 100.0:
        raise ValueError(f"{name} must be in (0, 100], got {numeric!r}")
    return _clean_zero(numeric / 100.0 if numeric > 1.0 else numeric)


def _clamp(value: float, lower: float, upper: float) -> float:
    return _clean_zero(max(lower, min(upper, value)))


def _round_series(values: Sequence[float]) -> list[float]:
    return [_round_clean(value, 4) for value in values]


def _fsum_finite(values: Sequence[float], name: str) -> float:
    try:
        total = math.fsum(values)
    except OverflowError as exc:
        raise ValueError(f"{name} overflowed to non-finite value") from exc
    if not math.isfinite(total):
        raise ValueError(f"{name} overflowed to non-finite value")
    return _clean_zero(total)


def _neumaier_add(total: float, comp: float, value: float) -> tuple[float, float]:
    updated = total + value
    if abs(total) >= abs(value):
        comp += (total - updated) + value
    else:
        comp += (value - updated) + total
    return updated, comp


def _validate_topology_row(row: object, index: int) -> LECTopologyRow:
    if not isinstance(row, LECTopologyRow):
        raise ValueError(f"topology[{index}] must be an LECTopologyRow instance")
    bus = _coerce_int(row.bus, f"topology[{index}].bus")
    if not isinstance(row.name, str):
        raise ValueError(f"topology[{index}].name must be a string")
    ps_limit_kw = _coerce_finite_float(
        row.ps_limit_kw, f"topology[{index}].ps_limit_kw", allow_negative=False
    )
    ph_limit_kw = _coerce_finite_float(
        row.ph_limit_kw, f"topology[{index}].ph_limit_kw", allow_negative=False
    )
    soc_ini_pct = _coerce_finite_float(
        row.soc_ini_pct, f"topology[{index}].soc_ini_pct", allow_negative=False
    )
    soc_max_pct = _coerce_finite_float(
        row.soc_max_pct, f"topology[{index}].soc_max_pct", allow_negative=False
    )
    soc_min_pct = _coerce_finite_float(
        row.soc_min_pct, f"topology[{index}].soc_min_pct", allow_negative=False
    )
    soc_min = _pct(soc_min_pct, f"topology[{index}].soc_min_pct")
    soc_max = _pct(soc_max_pct, f"topology[{index}].soc_max_pct")
    soc_ini = _pct(soc_ini_pct, f"topology[{index}].soc_ini_pct")
    if soc_min > soc_max:
        raise ValueError(
            f"topology[{index}].soc_min_pct ({soc_min_pct}) cannot exceed "
            f"soc_max_pct ({soc_max_pct})"
        )
    if not (soc_min <= soc_ini <= soc_max):
        raise ValueError(
            f"topology[{index}].soc_ini_pct ({soc_ini_pct}) must be within "
            f"[{soc_min_pct}, {soc_max_pct}]"
        )
    pess_limit_kw = _coerce_finite_float(
        row.pess_limit_kw, f"topology[{index}].pess_limit_kw", allow_negative=False
    )
    battery_capacity_kwh = _coerce_finite_float(
        row.battery_capacity_kwh,
        f"topology[{index}].battery_capacity_kwh",
        allow_negative=False,
    )
    e_cycle = _coerce_finite_float(
        row.e_cycle, f"topology[{index}].e_cycle", allow_negative=False
    )
    pess_ramp_kw = _coerce_finite_float(
        row.pess_ramp_kw, f"topology[{index}].pess_ramp_kw", allow_negative=False
    )
    eff_ch_pct = _coerce_finite_float(
        row.eff_ch_pct, f"topology[{index}].eff_ch_pct", strictly_positive=True
    )
    eff_dis_pct = _coerce_finite_float(
        row.eff_dis_pct, f"topology[{index}].eff_dis_pct", strictly_positive=True
    )
    _pct_positive(eff_ch_pct, f"topology[{index}].eff_ch_pct")
    _pct_positive(eff_dis_pct, f"topology[{index}].eff_dis_pct")
    return LECTopologyRow(
        bus=bus,
        name=row.name,
        ps_limit_kw=ps_limit_kw,
        ph_limit_kw=ph_limit_kw,
        soc_ini_pct=soc_ini_pct,
        soc_max_pct=soc_max_pct,
        soc_min_pct=soc_min_pct,
        pess_limit_kw=pess_limit_kw,
        battery_capacity_kwh=battery_capacity_kwh,
        e_cycle=e_cycle,
        pess_ramp_kw=pess_ramp_kw,
        eff_ch_pct=eff_ch_pct,
        eff_dis_pct=eff_dis_pct,
    )


def _topology_for_bus(
    topology: Sequence[LECTopologyRow],
    index: int,
) -> LECTopologyRow:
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


def _validate_matrix(
    rows: object,
    *,
    name: str,
    expected_buses: int | None = None,
    expected_horizon: int | None = None,
) -> list[list[float]]:
    row_seq = _require_sequence(rows, name)
    if not row_seq:
        raise ValueError("LEC profile must include at least one bus")
    if expected_buses is not None and len(row_seq) != expected_buses:
        raise ValueError(
            f"{name} bus count {len(row_seq)} does not match expected {expected_buses}"
        )

    validated: list[list[float]] = []
    horizon = expected_horizon
    for bus_idx, raw_row in enumerate(row_seq):
        values = _require_sequence(raw_row, f"{name}[{bus_idx}]")
        if horizon is None:
            horizon = len(values)
        elif len(values) != horizon:
            raise ValueError(
                f"{name}[{bus_idx}] length {len(values)} does not match "
                f"expected horizon {horizon}"
            )
        if horizon <= 0:
            raise ValueError("LEC profile horizon must be positive")
        validated.append(
            [
                _coerce_finite_float(
                    val, f"{name}[{bus_idx}][{hour}]", allow_negative=False
                )
                for hour, val in enumerate(values)
            ]
        )
    return validated


def _validate_horizon_series(
    values: object,
    *,
    name: str,
    horizon: int,
    allow_negative: bool = True,
    strictly_positive: bool = False,
) -> list[float]:
    seq = _require_sequence(values, name)
    if len(seq) != horizon:
        raise ValueError(
            f"{name} length {len(seq)} does not match expected horizon {horizon}"
        )
    return [
        _coerce_finite_float(
            val,
            f"{name}[{hour}]",
            allow_negative=allow_negative,
            strictly_positive=strictly_positive,
        )
        for hour, val in enumerate(seq)
    ]


def _scale_matrix(
    rows: list[list[float]],
    scale: float,
    name: str,
) -> list[list[float]]:
    scaled: list[list[float]] = []
    for bus_idx, row in enumerate(rows):
        scaled_row: list[float] = []
        for hour, value in enumerate(row):
            product = value * scale
            if not math.isfinite(product):
                raise ValueError(f"{name}[{bus_idx}][{hour}] overflowed after scaling")
            scaled_row.append(_clean_zero(product))
        scaled.append(scaled_row)
    return scaled


def solve_lec_dispatch(
    profile: LECProfile,
    topology: Sequence[LECTopologyRow],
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
    if not isinstance(profile, LECProfile):
        raise ValueError("profile must be an LECProfile instance")

    demand_by_bus = _validate_matrix(profile.demand_by_bus, name="demand_by_bus")
    bus_count = len(demand_by_bus)
    horizon = len(demand_by_bus[0])
    pv_by_bus = _validate_matrix(
        profile.pv_by_bus,
        name="pv_by_bus",
        expected_buses=bus_count,
        expected_horizon=horizon,
    )
    prices = _validate_horizon_series(
        profile.prices_eur_kwh,
        name="prices_eur_kwh",
        horizon=horizon,
        allow_negative=True,
    )
    co2_factors = _validate_horizon_series(
        profile.co2_factor_kg_kwh,
        name="co2_factor_kg_kwh",
        horizon=horizon,
        allow_negative=False,
    )
    delta_t = _validate_horizon_series(
        profile.delta_t_hours,
        name="delta_t_hours",
        horizon=horizon,
        allow_negative=False,
        strictly_positive=True,
    )

    topology_seq = _require_sequence(topology, "topology")
    validated_topology = [
        _validate_topology_row(row, idx) for idx, row in enumerate(topology_seq)
    ]

    ps_scale = _coerce_finite_float(
        ps_limit_scale, "ps_limit_scale", allow_negative=False
    )
    pv_mult = _coerce_finite_float(pv_scale, "pv_scale", allow_negative=False)
    pd_mult = _coerce_finite_float(pd_scale, "pd_scale", allow_negative=False)
    ec_mult = _coerce_finite_float(ec_scale, "ec_scale", allow_negative=False)
    pess_lim_mult = _coerce_finite_float(
        pess_limit_scale, "pess_limit_scale", allow_negative=False
    )
    pess_ramp_mult = _coerce_finite_float(
        pess_ramp_scale, "pess_ramp_scale", allow_negative=False
    )
    bess_ratio = _coerce_finite_float(
        ratio_bess_used, "ratio_bess_used", allow_negative=False
    )

    ps_limit = (
        validated_topology[0].ps_limit_kw if validated_topology else 0.0
    ) * ps_scale
    if not math.isfinite(ps_limit):
        raise ValueError("ps_limit overflowed after scaling")
    ps_limit = _clean_zero(ps_limit)

    house_pv_ori = _scale_matrix(pv_by_bus, pv_mult, "house_pv_ori")
    house_pd_ori = _scale_matrix(demand_by_bus, pd_mult, "house_pd_ori")
    house_pv_actual = [row.copy() for row in house_pv_ori]
    house_pd_actual = [row.copy() for row in house_pd_ori]
    alpha = [[1.0] * horizon for _ in range(bus_count)]
    beta = [[1.0] * horizon for _ in range(bus_count)]

    pess_ch_by_bus = [[0.0] * horizon for _ in range(bus_count)]
    pess_dis_by_bus = [[0.0] * horizon for _ in range(bus_count)]
    pess_by_bus = [[0.0] * horizon for _ in range(bus_count)]
    soc_by_bus = [[0.0] * horizon for _ in range(bus_count)]
    ph_by_bus = [[0.0] * horizon for _ in range(bus_count)]

    bus_rows = [_topology_for_bus(validated_topology, idx) for idx in range(bus_count)]
    capacities: list[float] = []
    p_limits: list[float] = []
    eff_ch_by_bus: list[float] = []
    eff_dis_by_bus: list[float] = []
    soc_min_by_bus: list[float] = []
    soc_max_by_bus: list[float] = []
    soc_kwh: list[float] = []
    cycle_budget: list[float] = []
    cycle_used: list[float] = []
    cycle_comp: list[float] = []

    for idx, row in enumerate(bus_rows):
        capacity = row.battery_capacity_kwh * ec_mult
        p_limit = row.pess_limit_kw * pess_lim_mult
        ramp_limit = row.pess_ramp_kw * pess_ramp_mult
        if not (
            math.isfinite(capacity)
            and math.isfinite(p_limit)
            and math.isfinite(ramp_limit)
        ):
            raise ValueError(
                f"Battery parameters for bus {idx} overflowed after scaling"
            )
        if ramp_limit > 0.0:
            p_limit = min(p_limit, ramp_limit)

        eff_ch = _pct_positive(row.eff_ch_pct, f"bus[{idx}].eff_ch_pct")
        eff_dis = _pct_positive(row.eff_dis_pct, f"bus[{idx}].eff_dis_pct")
        soc_min = _pct(row.soc_min_pct, f"bus[{idx}].soc_min_pct") * capacity
        soc_max = _pct(row.soc_max_pct, f"bus[{idx}].soc_max_pct") * capacity
        soc_init = _pct(row.soc_ini_pct, f"bus[{idx}].soc_ini_pct") * capacity
        budget = capacity * row.e_cycle * bess_ratio
        if not math.isfinite(budget):
            raise ValueError(f"Cycle budget for bus {idx} overflowed")

        capacities.append(_clean_zero(capacity))
        p_limits.append(_clean_zero(p_limit))
        eff_ch_by_bus.append(eff_ch)
        eff_dis_by_bus.append(eff_dis)
        soc_min_by_bus.append(_clean_zero(soc_min))
        soc_max_by_bus.append(_clean_zero(soc_max))
        soc_kwh.append(_clean_zero(soc_init))
        cycle_budget.append(_clean_zero(max(0.0, budget)))
        cycle_used.append(0.0)
        cycle_comp.append(0.0)

    ps_imp: list[float] = []
    ps_exp: list[float] = []
    lec_pess_ch_sum: list[float] = []
    lec_pess_dis_sum: list[float] = []
    lec_pess_sum: list[float] = []

    for hour in range(horizon):
        dt = delta_t[hour]
        for idx, row in enumerate(bus_rows):
            capacity = capacities[idx]
            p_limit = p_limits[idx]
            eff_ch = eff_ch_by_bus[idx]
            eff_dis = eff_dis_by_bus[idx]
            soc_min = soc_min_by_bus[idx]
            soc_max = soc_max_by_bus[idx]
            net = house_pd_actual[idx][hour] - house_pv_actual[idx][hour]

            if capacity > 0.0 and p_limit > 0.0 and net < 0.0:
                used = cycle_used[idx] + cycle_comp[idx]
                cycle_room = max(0.0, cycle_budget[idx] - used)
                charge = min(
                    -net,
                    p_limit,
                    (soc_max - soc_kwh[idx]) / (eff_ch * dt),
                    cycle_room / dt,
                )
                charge = _clean_zero(max(0.0, charge))
                pess_ch_by_bus[idx][hour] = charge
                pess_by_bus[idx][hour] = charge
                soc_kwh[idx] += charge * eff_ch * dt
                cycle_used[idx], cycle_comp[idx] = _neumaier_add(
                    cycle_used[idx], cycle_comp[idx], charge * dt
                )
                net += charge
            elif capacity > 0.0 and p_limit > 0.0 and net > 0.0:
                used = cycle_used[idx] + cycle_comp[idx]
                cycle_room = max(0.0, cycle_budget[idx] - used)
                discharge = min(
                    net,
                    p_limit,
                    (soc_kwh[idx] - soc_min) * eff_dis / dt,
                    cycle_room / dt,
                )
                discharge = _clean_zero(max(0.0, discharge))
                pess_dis_by_bus[idx][hour] = discharge
                pess_by_bus[idx][hour] = _clean_zero(-discharge)
                soc_kwh[idx] -= (discharge * dt) / eff_dis
                cycle_used[idx], cycle_comp[idx] = _neumaier_add(
                    cycle_used[idx], cycle_comp[idx], discharge * dt
                )
                net -= discharge

            soc_kwh[idx] = (
                _clamp(soc_kwh[idx], soc_min, soc_max) if capacity > 0.0 else 0.0
            )
            soc_by_bus[idx][hour] = (
                _clean_zero(soc_kwh[idx] / capacity * 100.0) if capacity > 0.0 else 0.0
            )
            ph_by_bus[idx][hour] = _clamp(net, -row.ph_limit_kw, row.ph_limit_kw)

        total_exchange = _fsum_finite(
            [ph_by_bus[idx][hour] for idx in range(bus_count)], "total_exchange"
        )
        if total_exchange >= 0.0:
            ps_imp.append(_clean_zero(min(total_exchange, ps_limit)))
            ps_exp.append(0.0)
        else:
            ps_imp.append(0.0)
            ps_exp.append(_clean_zero(min(-total_exchange, ps_limit)))

        lec_pess_ch_sum.append(
            _fsum_finite(
                [pess_ch_by_bus[idx][hour] for idx in range(bus_count)],
                "lec_pess_ch_sum",
            )
        )
        lec_pess_dis_sum.append(
            _fsum_finite(
                [pess_dis_by_bus[idx][hour] for idx in range(bus_count)],
                "lec_pess_dis_sum",
            )
        )
        lec_pess_sum.append(
            _fsum_finite(
                [pess_by_bus[idx][hour] for idx in range(bus_count)], "lec_pess_sum"
            )
        )

    lec_pv_ori = [
        _fsum_finite(
            [house_pv_ori[idx][hour] for idx in range(bus_count)], "lec_pv_ori"
        )
        for hour in range(horizon)
    ]
    lec_pd_ori = [
        _fsum_finite(
            [house_pd_ori[idx][hour] for idx in range(bus_count)], "lec_pd_ori"
        )
        for hour in range(horizon)
    ]
    lec_pv_actual = [
        _fsum_finite(
            [house_pv_actual[idx][hour] for idx in range(bus_count)], "lec_pv_actual"
        )
        for hour in range(horizon)
    ]
    lec_pd_actual = [
        _fsum_finite(
            [house_pd_actual[idx][hour] for idx in range(bus_count)], "lec_pd_actual"
        )
        for hour in range(horizon)
    ]
    p_sc = [
        _clean_zero(
            max(0.0, min(lec_pd_actual[hour] + lec_pess_sum[hour], lec_pv_actual[hour]))
        )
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
        prices_eur_kwh=_round_series(prices),
        co2_factor_kg_kwh=_round_series(co2_factors),
        delta_t_hours=list(delta_t),
        ps_limit_kw=_round_clean(ps_limit, 4),
        battery_capacity_kwh_by_bus=[_round_clean(cap, 4) for cap in capacities],
        e_cycle_by_bus=[_clean_zero(row.e_cycle) for row in bus_rows],
    )
