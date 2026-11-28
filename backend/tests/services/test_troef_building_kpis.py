"""Tests for TROEF building KPI computation."""

import numpy as np
import pytest

from app.services.calculations.troef_building_kpis import (
    KpiResult,
    compute_kpis,
)
from app.services.calculations.troef_building_solver import DailyDispatchResult


def _make_result(
    p_imp: float = 2.0,
    p_exp: float = 0.5,
    b_ch: float = 0.0,
    b_dis: float = 0.0,
    soc: float = 0.5,
    length: int = 24,
) -> DailyDispatchResult:
    return DailyDispatchResult(
        B_ch_est=np.full(length, b_ch),
        B_dis_est=np.full(length, b_dis),
        SOC=np.full(length, soc),
        P_imp=np.full(length, p_imp),
        P_exp=np.full(length, p_exp),
    )


def _make_year(
    demand: float = 3.0,
    pv: float = 1.0,
    p_imp: float = 2.0,
    p_exp: float = 0.0,
    b_ch: float = 0.0,
    b_dis: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, list[DailyDispatchResult]]:
    n = 8760
    demand_arr = np.full(n, demand)
    pv_arr = np.full(n, pv)
    results = [
        _make_result(p_imp=p_imp, p_exp=p_exp, b_ch=b_ch, b_dis=b_dis)
        for _ in range(365)
    ]
    return demand_arr, pv_arr, results


class TestComputeKpis:
    def test_returns_kpi_result(self) -> None:
        demand, pv, results = _make_year()
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=0.0)
        assert isinstance(kpis, KpiResult)

    def test_kpi_result_has_required_keys(self) -> None:
        demand, pv, results = _make_year()
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=0.0)
        for key in ("SC", "SS", "BESS", "FP", "Cap", "Cost"):
            assert hasattr(kpis, key), f"KpiResult missing field {key}"

    def test_sc_zero_when_no_pv(self) -> None:
        # SC = self-consumption = PV used locally / total PV generated
        # If PV = 0, SC should be 0 (or handled gracefully)
        demand, _, results = _make_year(pv=0.0, p_exp=0.0)
        pv = np.zeros(8760)
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=0.0)
        assert kpis.SC == pytest.approx(0.0)

    def test_sc_one_when_all_pv_consumed_locally(self) -> None:
        # demand = pv, no export → SC = 1.0
        n = 8760
        demand = np.full(n, 3.0)
        pv = np.full(n, 3.0)
        results = [_make_result(p_imp=0.0, p_exp=0.0, length=24) for _ in range(365)]
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=0.0)
        assert kpis.SC == pytest.approx(1.0, abs=1e-6)

    def test_ss_one_when_fully_self_sufficient(self) -> None:
        # SS = self-sufficiency = demand met locally / total demand
        # If P_imp = 0, SS = 1.0
        n = 8760
        demand = np.full(n, 2.0)
        pv = np.full(n, 4.0)
        results = [_make_result(p_imp=0.0, p_exp=2.0, length=24) for _ in range(365)]
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=0.0)
        assert kpis.SS == pytest.approx(1.0, abs=1e-6)

    def test_ss_zero_when_fully_grid_dependent(self) -> None:
        n = 8760
        demand = np.full(n, 3.0)
        pv = np.zeros(n)
        results = [_make_result(p_imp=3.0, p_exp=0.0, length=24) for _ in range(365)]
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=0.0)
        assert kpis.SS == pytest.approx(0.0, abs=1e-6)

    def test_bess_utilisation_zero_without_battery(self) -> None:
        demand, pv, results = _make_year(b_ch=0.0, b_dis=0.0)
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=0.0)
        assert kpis.BESS == pytest.approx(0.0)

    def test_fp_non_negative(self) -> None:
        demand, pv, results = _make_year()
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=0.0)
        assert kpis.FP >= 0.0

    def test_cap_non_negative(self) -> None:
        demand, pv, results = _make_year()
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=5.0)
        assert kpis.Cap >= 0.0

    def test_cost_non_negative(self) -> None:
        demand, pv, results = _make_year()
        kpis = compute_kpis(demand, pv, results, bat_cap_kwh=0.0)
        assert kpis.Cost >= 0.0
