from __future__ import annotations

from app.services.calculations.troef_lec_kpis import compute_lec_kpis
from app.services.calculations.troef_lec_solver import LECDispatchResult


def test_compute_lec_kpis_ports_troef_self_consumption_and_peak_metrics() -> None:
    result = LECDispatchResult(
        ps_imp=[0.0, 4.0],
        ps_exp=[2.0, 0.0],
        ph_by_bus=[[0.0, 4.0]],
        lec_pv_ori=[6.0, 1.0],
        lec_pv_actual=[6.0, 1.0],
        lec_pd_ori=[1.0, 8.0],
        lec_pd_actual=[1.0, 8.0],
        lec_pess_ch_sum=[3.0, 0.0],
        lec_pess_dis_sum=[0.0, 3.0],
        lec_pess_sum=[3.0, -3.0],
        p_sc=[4.0, 1.0],
        house_pv_ori=[[6.0, 1.0]],
        house_pv_actual=[[6.0, 1.0]],
        house_pd_ori=[[1.0, 8.0]],
        house_pd_actual=[[1.0, 8.0]],
        pess_ch_by_bus=[[3.0, 0.0]],
        pess_dis_by_bus=[[0.0, 3.0]],
        soc_by_bus=[[80.0, 50.0]],
        pess_by_bus=[[3.0, -3.0]],
        alpha=[[1.0, 1.0]],
        beta=[[1.0, 1.0]],
        prices_eur_kwh=[0.20, 0.30],
        co2_factor_kg_kwh=[0.4, 0.5],
        delta_t_hours=[1.0, 1.0],
        ps_limit_kw=5.0,
        battery_capacity_kwh_by_bus=[10.0],
        e_cycle_by_bus=[1.0],
    )

    kpis = compute_lec_kpis(result)

    assert kpis["sc"] == 0.7143
    assert kpis["ss"] == 0.5556
    assert kpis["cost"] == 0.8
    assert kpis["co2"] == 2.0
    assert kpis["bess"] == 0.6
    assert kpis["fp"] == 0.4
    assert kpis["peak_count"] == 0
    assert kpis["peak_count_ori"] == 1
    assert kpis["peak_delta"] == 1
    assert kpis["peak_kwh_delta"] == 2.0
