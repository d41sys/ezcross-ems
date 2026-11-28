"""Tests for the TROEF building solver module."""

import numpy as np

from app.services.calculations.troef_building_kpis import (
    TroefKpiResult,  # noqa: F401 — import verifies symbol exists
    compute_kpis,
)
from app.services.calculations.troef_building_solver import (
    TroefSolverInput,
    TroefSolverResult,  # noqa: F401 — import verifies symbol exists
    solve_building_day,  # noqa: F401 — import verifies symbol exists
    solve_building_year,
)


def make_flat_profile(n_hours: int = 8760, value: float = 1.0) -> list[float]:
    return [value] * n_hours


def make_sine_profile(
    n_hours: int = 8760, amplitude: float = 1.0, offset: float = 2.0
) -> list[float]:
    return [offset + amplitude * np.sin(2 * np.pi * h / 24) for h in range(n_hours)]


class TestSolveBuildingYear:
    def test_no_battery_case(self):
        """Without BESS, all demand is served from grid or PV."""
        inp = TroefSolverInput(
            demand=make_flat_profile(value=3.0),
            pv=make_flat_profile(value=1.0),
            prices_import=make_flat_profile(value=0.2),
            prices_export=make_flat_profile(value=0.05),
            bat_cap=0.0,
            bat_lim_rate=0.0,
            bat_ch_eff=0.95,
            bat_disch_eff=0.95,
            soc_max=0.9,
            soc_min=0.1,
            soc_last=0.5,
            bat_cycle=0,
            sim_power_contract=10.0,
        )
        result = solve_building_year(inp)
        assert len(result.p_import) == 8760
        assert len(result.p_export) == 8760
        assert len(result.soc) == 8760
        # No battery → all SoC values are 0
        assert all(s == 0.0 for s in result.soc)
        # Import ≈ demand - pv = 2.0 each hour
        assert abs(result.p_import[0] - 2.0) < 0.01

    def test_active_battery_case(self):
        """With BESS, some import is shifted."""
        inp = TroefSolverInput(
            demand=make_flat_profile(value=3.0),
            pv=make_sine_profile(amplitude=2.0, offset=2.0),  # max 4 kW
            prices_import=make_flat_profile(value=0.2),
            prices_export=make_flat_profile(value=0.05),
            bat_cap=10.0,
            bat_lim_rate=5.0,
            bat_ch_eff=0.95,
            bat_disch_eff=0.95,
            soc_max=0.9,
            soc_min=0.1,
            soc_last=0.5,
            bat_cycle=300,
            sim_power_contract=10.0,
        )
        result = solve_building_year(inp)
        assert len(result.b_charge) == 8760
        assert len(result.b_discharge) == 8760
        # Some non-zero battery activity expected
        assert any(c > 0 for c in result.b_charge)

    def test_result_has_all_fields(self):
        """Result contains all required series."""
        inp = TroefSolverInput(
            demand=make_flat_profile(value=2.0),
            pv=make_flat_profile(value=1.0),
            prices_import=make_flat_profile(value=0.22),
            prices_export=make_flat_profile(value=0.06),
            bat_cap=5.0,
            bat_lim_rate=2.5,
            bat_ch_eff=0.95,
            bat_disch_eff=0.95,
            soc_max=0.9,
            soc_min=0.1,
            soc_last=0.5,
            bat_cycle=200,
            sim_power_contract=8.0,
        )
        result = solve_building_year(inp)
        assert result.p_import is not None
        assert result.p_export is not None
        assert result.b_charge is not None
        assert result.b_discharge is not None
        assert result.soc is not None


class TestComputeKpis:
    def test_self_consumption_with_no_export(self):
        """When all PV is consumed, SC = 1.0."""
        pv = [1.0] * 8760
        p_export = [0.0] * 8760
        kpis = compute_kpis(
            pv=pv,
            p_export=p_export,
            demand=[2.0] * 8760,
            p_import=[1.0] * 8760,
            bat_cap=0.0,
        )
        assert abs(kpis.sc - 1.0) < 0.001

    def test_self_sufficiency_with_no_import(self):
        """When all demand is met by PV, SS = 1.0."""
        demand = [1.0] * 8760
        p_import = [0.0] * 8760
        kpis = compute_kpis(
            pv=[2.0] * 8760,
            p_export=[1.0] * 8760,
            demand=demand,
            p_import=p_import,
            bat_cap=0.0,
        )
        assert abs(kpis.ss - 1.0) < 0.001
