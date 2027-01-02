"""Pure unit tests for P15 2D PV x BESS capacity sweep & sensitivity grid."""

from __future__ import annotations

import math

import pytest

from app.services.calculations.capacity_sweep import compute_capacity_sweep_grid


def _sample_profiles() -> tuple[list[float], list[float]]:
    """Return realistic 24-hour commercial load (kW) and unit PV (kW/kWp) profiles."""
    load_kw = [
        18.0,
        16.0,
        15.0,
        15.0,
        16.0,
        20.0,
        28.0,
        42.0,
        55.0,
        62.0,
        65.0,
        68.0,
        66.0,
        64.0,
        60.0,
        58.0,
        56.0,
        48.0,
        36.0,
        28.0,
        24.0,
        22.0,
        20.0,
        19.0,
    ]
    pv_unit = [
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.02,
        0.10,
        0.26,
        0.46,
        0.65,
        0.79,
        0.86,
        0.88,
        0.82,
        0.70,
        0.52,
        0.31,
        0.12,
        0.02,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]
    return load_kw, pv_unit


def test_capacity_sweep_grid_dimensions_and_baseline_invariants() -> None:
    load_kw, pv_unit = _sample_profiles()
    result = compute_capacity_sweep_grid(
        {
            "load_kw": load_kw,
            "pv_unit_profile_kw_per_kwp": pv_unit,
            "pv_capacities_kwp": [0.0, 30.0, 60.0, 90.0],
            "bess_capacities_kwh": [0.0, 40.0, 80.0],
            "import_tariff_eur_per_kwh": 0.30,
            "export_tariff_eur_per_kwh": 0.06,
            "demand_charge_eur_per_kw_year": 45.0,
        }
    )

    assert result["grid_shape"] == {"pv_count": 4, "bess_count": 3}
    assert len(result["grid"]) == 12
    assert len(result["matrices"]["annualized_total_cost_eur"]) == 4
    assert all(len(row) == 3 for row in result["matrices"]["annualized_total_cost_eur"])

    baseline = result["baseline"]
    assert baseline["pv_kwp"] == 0.0
    assert baseline["bess_kwh"] == 0.0
    assert baseline["capex_eur"] == 0.0
    assert baseline["self_sufficiency_pct"] == 0.0
    assert math.isclose(baseline["peak_import_kw"], max(load_kw), rel_tol=1e-9)

    optimal = result["optimal"]
    assert optimal["annualized_total_cost_eur"] <= baseline["annualized_total_cost_eur"]
    assert result["baseline_delta"]["annualized_cost_savings_eur"] >= 0.0
    assert optimal["pv_kwp"] > 0.0

    # Matrix cell matches flat grid cell at optimal indices
    pv_idx = optimal["pv_index"]
    bess_idx = optimal["bess_index"]
    assert math.isclose(
        result["matrices"]["annualized_total_cost_eur"][pv_idx][bess_idx],
        optimal["annualized_total_cost_eur"],
        rel_tol=1e-9,
    )

    # Tornado sensitivity is populated for the optimum
    tornado = result["tornado_sensitivity"]
    assert "tornado" in tornado and len(tornado["tornado"]) == 3


def test_capacity_sweep_monotonic_self_sufficiency_with_pv_and_bess() -> None:
    load_kw, pv_unit = _sample_profiles()
    result = compute_capacity_sweep_grid(
        {
            "load_kw": load_kw,
            "pv_unit_profile_kw_per_kwp": pv_unit,
            "pv_min_kwp": 0.0,
            "pv_max_kwp": 120.0,
            "pv_steps": 5,
            "bess_min_kwh": 0.0,
            "bess_max_kwh": 100.0,
            "bess_steps": 5,
        }
    )

    ss_matrix = result["matrices"]["self_sufficiency_pct"]
    # Increasing PV at fixed BESS=0 must non-decrease self-sufficiency
    for i in range(len(ss_matrix) - 1):
        assert ss_matrix[i + 1][0] >= ss_matrix[i][0] - 1e-9

    # Increasing BESS at large PV (120 kWp) must non-decrease self-sufficiency
    last_row = ss_matrix[-1]
    for j in range(len(last_row) - 1):
        assert last_row[j + 1] >= last_row[j] - 1e-9
    assert last_row[-1] > last_row[0]


def test_capacity_sweep_rejects_invalid_inputs() -> None:
    load_kw, pv_unit = _sample_profiles()

    with pytest.raises(ValueError, match="length"):
        compute_capacity_sweep_grid(
            {
                "load_kw": load_kw,
                "pv_unit_profile_kw_per_kwp": pv_unit[:-1],
            }
        )

    with pytest.raises(ValueError, match="finite"):
        compute_capacity_sweep_grid(
            {
                "load_kw": [float("nan"), *load_kw[1:]],
                "pv_unit_profile_kw_per_kwp": pv_unit,
            }
        )

    with pytest.raises(ValueError, match="bess_soc_min"):
        compute_capacity_sweep_grid(
            {
                "load_kw": load_kw,
                "pv_unit_profile_kw_per_kwp": pv_unit,
                "bess_soc_min": 0.8,
                "bess_soc_max": 0.2,
            }
        )

    with pytest.raises(ValueError, match="pv_min_kwp"):
        compute_capacity_sweep_grid(
            {
                "load_kw": load_kw,
                "pv_unit_profile_kw_per_kwp": pv_unit,
                "pv_min_kwp": 100.0,
                "pv_max_kwp": 20.0,
            }
        )


@pytest.mark.parametrize("hours", [24, 168])
def test_a_battery_saves_nothing_without_sun_or_a_price_that_changes(
    hours: int,
) -> None:
    result = compute_capacity_sweep_grid(
        {
            "load_kw": [10.0] * hours,
            "pv_unit_profile_kw_per_kwp": [0.0] * hours,
            "pv_capacities_kwp": [0.0],
            "bess_capacities_kwh": [0.0, 100.0],
            "import_tariff_eur_per_kwh": 0.30,
            "export_tariff_eur_per_kwh": 0.06,
            "demand_charge_eur_per_kw_year": 0.0,
        }
    )
    battery = result["grid"][1]
    assert battery["bess_kwh"] == 100.0
    assert battery["annual_energy_savings_eur"] == pytest.approx(0.0, abs=1e-6)
    assert battery["payback_years"] is None


def test_a_sunny_day_gives_back_what_the_battery_started_with() -> None:
    day = [0.0] * 8 + [1.0] * 8 + [0.0] * 8
    load = [5.0] * 24

    def annual(repeats: int) -> dict[str, float]:
        result = compute_capacity_sweep_grid(
            {
                "load_kw": load * repeats,
                "pv_unit_profile_kw_per_kwp": day * repeats,
                "pv_capacities_kwp": [20.0],
                "bess_capacities_kwh": [50.0],
                "import_tariff_eur_per_kwh": 0.30,
                "export_tariff_eur_per_kwh": 0.06,
                "demand_charge_eur_per_kw_year": 0.0,
            }
        )
        cell: dict[str, float] = result["grid"][0]
        return cell

    # Each day is like the other, so a day scaled to a year is a month scaled to a year.
    one, month = annual(1), annual(28)
    for name in ("annual_import_kwh", "annual_export_kwh", "annual_energy_cost_eur"):
        assert one[name] == pytest.approx(month[name], rel=1e-6)
