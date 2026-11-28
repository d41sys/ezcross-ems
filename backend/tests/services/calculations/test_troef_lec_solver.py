from __future__ import annotations

from app.services.calculations.troef_lec_profile import LECProfile
from app.services.calculations.troef_lec_solver import (
    LECTopologyRow,
    solve_lec_dispatch,
)


def _profile(*, demand: list[list[float]], pv: list[list[float]]) -> LECProfile:
    return LECProfile(
        building_ids=[idx + 1 for idx in range(len(demand))],
        building_names=[f"B{idx + 1}" for idx in range(len(demand))],
        demand_by_bus=demand,
        pv_by_bus=pv,
        prices_eur_kwh=[0.2] * len(demand[0]),
        co2_factor_kg_kwh=[0.4] * len(demand[0]),
        delta_t_hours=[1.0] * len(demand[0]),
    )


def test_solve_lec_dispatch_without_battery_clips_transformer_exchange() -> None:
    result = solve_lec_dispatch(
        _profile(demand=[[8.0, 1.0]], pv=[[1.0, 6.0]]),
        [
            LECTopologyRow(
                bus=1,
                name="B1",
                ps_limit_kw=5.0,
                ph_limit_kw=10.0,
                soc_ini_pct=50.0,
                soc_max_pct=90.0,
                soc_min_pct=10.0,
                pess_limit_kw=0.0,
                battery_capacity_kwh=0.0,
                e_cycle=1.0,
                pess_ramp_kw=0.0,
                eff_ch_pct=95.0,
                eff_dis_pct=95.0,
            )
        ],
    )

    assert result.ps_imp == [5.0, 0.0]
    assert result.ps_exp == [0.0, 5.0]
    assert result.lec_pv_actual == [1.0, 6.0]
    assert result.lec_pd_actual == [8.0, 1.0]
    assert result.alpha == [[1.0, 1.0]]
    assert result.beta == [[1.0, 1.0]]


def test_solve_lec_dispatch_charges_and_discharges_battery_with_soc_bounds() -> None:
    result = solve_lec_dispatch(
        _profile(demand=[[1.0, 8.0]], pv=[[6.0, 1.0]]),
        [
            LECTopologyRow(
                bus=1,
                name="B1",
                ps_limit_kw=20.0,
                ph_limit_kw=20.0,
                soc_ini_pct=50.0,
                soc_max_pct=90.0,
                soc_min_pct=10.0,
                pess_limit_kw=3.0,
                battery_capacity_kwh=10.0,
                e_cycle=1.0,
                pess_ramp_kw=3.0,
                eff_ch_pct=100.0,
                eff_dis_pct=100.0,
            )
        ],
    )

    assert result.pess_ch_by_bus == [[3.0, 0.0]]
    assert result.pess_dis_by_bus == [[0.0, 3.0]]
    assert result.soc_by_bus == [[80.0, 50.0]]
    assert result.ps_exp == [2.0, 0.0]
    assert result.ps_imp == [0.0, 4.0]
    assert result.lec_pess_sum == [3.0, -3.0]
