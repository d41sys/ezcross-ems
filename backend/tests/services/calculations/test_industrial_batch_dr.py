"""Tests for IEC 62264 / ISA-95 industrial batch & process load-shifting DR engine."""

from __future__ import annotations

import ast
import math
import random
import time
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations import industrial_batch_dr as mod
from app.services.calculations.industrial_batch_dr import (
    evaluate_industrial_dr,
    schedule_industrial_batches,
    validate_industrial_batch_schedule,
)


# ---------------------------------------------------------------------------
# Module purity & static compliance tests
# ---------------------------------------------------------------------------
def test_module_stdlib_only_and_no_bare_sum() -> None:
    """Module imports only allowed stdlib modules and never calls bare sum()."""
    source_path = Path(mod.__file__ or "")
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    allowed_imports = {"__future__", "math", "typing", "collections"}
    imported: set[str] = set()
    bare_sum_lines: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                imported.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_lines.append(node.lineno)

    assert imported <= allowed_imports, (
        f"Disallowed imports: {imported - allowed_imports}"
    )
    assert bare_sum_lines == [], f"Found bare sum() calls on lines: {bare_sum_lines}"


# ---------------------------------------------------------------------------
# DAG validation, CPM & schedule verification tests
# ---------------------------------------------------------------------------
def test_validate_diamond_dag_cpm_exact() -> None:
    """CPM forward/backward pass computes exact EST/EF/LST/LF/slack on a diamond DAG."""
    jobs = [
        {
            "job_id": "mix",
            "duration_steps": 2,
            "power_kw": 50.0,
            "release_step": 0,
            "deadline_step": 10,
        },
        {
            "job_id": "heat",
            "duration_steps": 4,
            "power_kw": 120.0,
            "release_step": 0,
            "deadline_step": 10,
            "predecessors": ["mix", "mix"],  # duplicate pred deduplicated
        },
        {
            "job_id": "prep",
            "duration_steps": 2,
            "power_kw": 30.0,
            "release_step": 1,
            "deadline_step": 10,
            "predecessors": ["mix"],
        },
        {
            "job_id": "pack",
            "duration_steps": 2,
            "power_kw": 40.0,
            "release_step": 0,
            "deadline_step": 8,
            "predecessors": ["heat", "prep"],
        },
    ]

    res = validate_industrial_batch_schedule({"horizon_steps": 10, "jobs": jobs})
    assert res["dag_valid"] is True
    assert res["schedule_checked"] is False
    assert res["schedule_feasible"] is None
    assert res["violations"] == []

    cpm = res["cpm"]
    # mix: [0,2) -> heat: [2,6) -> pack: [6,8) is critical (slack 0)
    assert cpm["mix"] == {
        "earliest_start": 0,
        "earliest_finish": 2,
        "latest_start": 0,
        "latest_finish": 2,
        "slack_steps": 0,
    }
    assert cpm["heat"] == {
        "earliest_start": 2,
        "earliest_finish": 6,
        "latest_start": 2,
        "latest_finish": 6,
        "slack_steps": 0,
    }
    assert cpm["prep"] == {
        "earliest_start": 2,
        "earliest_finish": 4,
        "latest_start": 4,
        "latest_finish": 6,
        "slack_steps": 2,
    }
    assert cpm["pack"] == {
        "earliest_start": 6,
        "earliest_finish": 8,
        "latest_start": 6,
        "latest_finish": 8,
        "slack_steps": 0,
    }
    assert res["critical_path_jobs"] == ["mix", "heat", "pack"]


@pytest.mark.parametrize(
    "jobs,match",
    [
        (
            [
                {
                    "job_id": "A",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "predecessors": ["A"],
                },
            ],
            "Self-loop",
        ),
        (
            [
                {
                    "job_id": "A",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "predecessors": ["B"],
                },
                {
                    "job_id": "B",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "predecessors": ["A"],
                },
            ],
            "Cyclic",
        ),
        (
            [
                {"job_id": "root", "duration_steps": 1, "power_kw": 10.0},
                {
                    "job_id": "A",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "predecessors": ["C"],
                },
                {
                    "job_id": "B",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "predecessors": ["A"],
                },
                {
                    "job_id": "C",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "predecessors": ["B"],
                },
            ],
            "Cyclic",
        ),
        (
            [
                {
                    "job_id": "A",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "predecessors": ["ghost"],
                },
            ],
            "Unknown predecessor",
        ),
        (
            [
                {"job_id": "A", "duration_steps": 1, "power_kw": 10.0},
                {"job_id": "A", "duration_steps": 2, "power_kw": 20.0},
            ],
            "Duplicate job_id",
        ),
        (
            [
                {
                    "job_id": "A",
                    "duration_steps": 5,
                    "power_kw": 10.0,
                    "release_step": 4,
                    "deadline_step": 8,
                },
            ],
            "Impossible window",
        ),
        (
            [
                {
                    "job_id": "A",
                    "duration_steps": 4,
                    "power_kw": 10.0,
                    "release_step": 1,
                    "deadline_step": 8,
                },
                {
                    "job_id": "B",
                    "duration_steps": 4,
                    "power_kw": 10.0,
                    "release_step": 0,
                    "deadline_step": 8,
                    "predecessors": ["A"],
                },
            ],
            "Impossible precedence-constrained window",
        ),
    ],
)
def test_validate_rejects_invalid_dags_and_impossible_windows(
    jobs: list[dict[str, Any]],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        validate_industrial_batch_schedule({"horizon_steps": 8, "jobs": jobs})


def test_validate_proposed_schedule_violations_and_valid_cases() -> None:
    """Validator catches release, deadline, horizon, precedence, shed, cap, and key violations."""
    jobs = [
        {
            "job_id": "A",
            "duration_steps": 2,
            "power_kw": 80.0,
            "release_step": 1,
            "deadline_step": 6,
            "interruptible": True,
        },
        {
            "job_id": "B",
            "duration_steps": 2,
            "power_kw": 70.0,
            "release_step": 0,
            "deadline_step": 6,
            "predecessors": ["A"],
            "interruptible": False,
        },
    ]

    # Valid schedule
    ok = validate_industrial_batch_schedule(
        {
            "horizon_steps": 6,
            "jobs": jobs,
            "base_load_kw": 20.0,
            "p_site_max_kw": 120.0,
            "schedule": {"A": 1, "B": 3},
        }
    )
    assert ok["schedule_checked"] is True
    assert ok["schedule_feasible"] is True
    assert ok["violations"] == []
    assert ok["batch_load_kw"] == [0.0, 80.0, 80.0, 70.0, 70.0, 0.0]
    assert ok["peak_demand_kw"] == pytest.approx(100.0)
    assert ok["scheduled_job_count"] == 2
    assert ok["shed_job_count"] == 0

    # Multiple simultaneous violations: release, precedence, site cap, unknown job
    bad = validate_industrial_batch_schedule(
        {
            "horizon_steps": 6,
            "jobs": jobs,
            "base_load_kw": 20.0,
            "p_site_max_kw": 120.0,
            "schedule": {"A": 0, "B": 1, "extra": 0},
        }
    )
    assert bad["schedule_feasible"] is False
    v_types = {v["type"] for v in bad["violations"]}
    assert "release_violation" in v_types
    assert "precedence_violation" in v_types
    assert "site_power_cap_violation" in v_types
    assert "unknown_job" in v_types

    # Shed predecessor while downstream is scheduled + missing job
    bad_shed = validate_industrial_batch_schedule(
        {
            "horizon_steps": 6,
            "jobs": jobs,
            "schedule": {"A": None, "B": 4},
        }
    )
    assert bad_shed["schedule_feasible"] is False
    assert {v["type"] for v in bad_shed["violations"]} == {"shed_predecessor_violation"}

    # Non-interruptible shed + deadline/horizon violations + missing job
    bad_non_int = validate_industrial_batch_schedule(
        {
            "horizon_steps": 6,
            "jobs": jobs,
            "schedule": {"A": 5, "B": None},
        }
    )
    assert bad_non_int["schedule_feasible"] is False
    v_types2 = {v["type"] for v in bad_non_int["violations"]}
    assert "non_interruptible_shed" in v_types2
    assert "deadline_violation" in v_types2
    assert "horizon_violation" in v_types2

    # Missing job
    bad_missing = validate_industrial_batch_schedule(
        {"horizon_steps": 6, "jobs": jobs, "schedule": {"A": 1}}
    )
    assert bad_missing["schedule_feasible"] is False
    assert {v["type"] for v in bad_missing["violations"]} == {"missing_job"}

    # Both interruptible shed together is valid
    jobs_both_int = [
        dict(jobs[0]),
        {**jobs[1], "interruptible": True},
    ]
    both_shed = validate_industrial_batch_schedule(
        {"horizon_steps": 6, "jobs": jobs_both_int, "schedule": {"A": None, "B": None}}
    )
    assert both_shed["schedule_feasible"] is True
    assert both_shed["shed_job_count"] == 2
    assert both_shed["scheduled_job_count"] == 0


def test_empty_jobs_handling() -> None:
    """Empty job list produces feasible zero-cost reconciled results."""
    res = evaluate_industrial_dr(
        {
            "horizon_steps": 4,
            "jobs": [],
            "electricity_price_eur_per_mwh": [50.0, 60.0, 70.0, 80.0],
            "base_load_kw": [10.0, 10.0, 10.0, 10.0],
        }
    )
    assert res["schedule_feasible"] is True
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True
    assert res["net_dr_value_eur"] == pytest.approx(0.0)
    assert res["baseline_batch_energy_kwh"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Analytical optimality: 1-job, chains, carbon, negative price, non-uniform profile
# ---------------------------------------------------------------------------
def test_single_job_exact_minimum_cost_and_15min_mtu() -> None:
    """Single 2-step job chooses exact minimum-cost window at 15-min MTU resolution."""
    prices = [120.0, 110.0, 90.0, 20.0, 25.0, 100.0, 130.0, 140.0]
    params: dict[str, Any] = {
        "dt_hours": 0.25,
        "electricity_price_eur_per_mwh": prices,
        "jobs": [
            {
                "job_id": "extruder",
                "duration_steps": 2,
                "power_kw": 200.0,
                "release_step": 0,
                "deadline_step": 8,
            }
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    assert res["baseline"]["schedule"]["extruder"] == 0
    assert res["optimized"]["schedule"]["extruder"] == 3  # steps 3,4: 20+25=45 EUR/MWh
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True

    # Analytical check: energy per step = 200 * 0.25 = 50 kWh = 0.05 MWh
    expected_base = 0.05 * (120.0 + 110.0)
    expected_opt = 0.05 * (20.0 + 25.0)
    assert res["baseline_total_cost_eur"] == pytest.approx(expected_base, rel=1e-9)
    assert res["optimized_total_cost_eur"] == pytest.approx(expected_opt, rel=1e-9)
    assert res["energy_cost_savings_eur"] == pytest.approx(
        expected_base - expected_opt, rel=1e-9
    )
    assert res["net_dr_value_eur"] == pytest.approx(
        expected_base - expected_opt, rel=1e-9
    )
    assert res["total_value_eur"] == pytest.approx(res["net_dr_value_eur"], rel=1e-12)
    assert res["shifted_job_count"] == 1


def test_serial_chain_exact_global_optimum_avoids_local_trap() -> None:
    """Exact chain DP escapes the single-job coordinate-descent local trap."""
    # Classic trap: [100, 100, 10, 11] with A(1) -> B(1).
    # Baseline ASAP: A=0, B=1 -> 200 EUR/MWh.
    # Coordinate descent stuck at A=0, B=2 -> 110 EUR/MWh.
    # Exact optimum: A=2, B=3 -> 21 EUR/MWh!
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [100.0, 100.0, 10.0, 11.0],
        "jobs": [
            {
                "job_id": "A",
                "duration_steps": 1,
                "power_kw": 1000.0,
                "release_step": 0,
                "deadline_step": 4,
            },
            {
                "job_id": "B",
                "duration_steps": 1,
                "power_kw": 1000.0,
                "release_step": 0,
                "deadline_step": 4,
                "predecessors": ["A"],
            },
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    assert res["baseline"]["schedule"] == {"A": 0, "B": 1}
    assert res["optimized"]["schedule"] == {"A": 2, "B": 3}
    assert res["baseline_total_cost_eur"] == pytest.approx(200.0, rel=1e-9)
    assert res["optimized_total_cost_eur"] == pytest.approx(21.0, rel=1e-9)
    assert res["energy_cost_savings_eur"] == pytest.approx(179.0, rel=1e-9)
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True


def test_carbon_price_shifts_to_low_emission_hours() -> None:
    """Carbon price shifts batch to cleanest grid hours even under flat electricity price."""
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [80.0, 80.0, 80.0, 80.0, 80.0, 80.0],
        "grid_ef_kg_per_kwh": [0.50, 0.50, 0.45, 0.10, 0.10, 0.40],
        "carbon_price_eur_per_tco2": 100.0,
        "jobs": [
            {
                "job_id": "kiln",
                "duration_steps": 2,
                "power_kw": 500.0,
                "release_step": 0,
                "deadline_step": 6,
            }
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    assert res["baseline"]["schedule"]["kiln"] == 0
    assert res["optimized"]["schedule"]["kiln"] == 3
    # Energy = 1000 kWh = 1 MWh. Baseline CO2 = 500 kg; Opt CO2 = 100 kg; diff = 400 kg.
    assert res["co2_reduction_kg"] == pytest.approx(400.0, rel=1e-9)
    assert res["carbon_cost_savings_eur"] == pytest.approx(40.0, rel=1e-9)
    assert res["energy_cost_savings_eur"] == pytest.approx(0.0, abs=1e-9)
    assert res["net_dr_value_eur"] == pytest.approx(40.0, rel=1e-9)
    assert res["cost_reconciled"] is True


def test_negative_wholesale_prices_attract_load_and_prevent_shedding() -> None:
    """Negative electricity prices earn revenue and keep interruptible job running."""
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [90.0, 90.0, -50.0, -50.0, 80.0],
        "jobs": [
            {
                "job_id": "electrolyser_batch",
                "duration_steps": 2,
                "power_kw": 500.0,
                "release_step": 0,
                "deadline_step": 5,
                "interruptible": True,
                "shed_compensation_eur_per_mwh": 10.0,
            }
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    assert res["optimized"]["schedule"]["electrolyser_batch"] == 2
    assert res["shed_job_count"] == 0
    # Baseline = 1.0 MWh * 90 = +90 EUR; Opt = 1.0 MWh * (-50) = -50 EUR -> savings 140 EUR
    assert res["optimized_total_cost_eur"] == pytest.approx(-50.0, rel=1e-9)
    assert res["energy_cost_savings_eur"] == pytest.approx(140.0, rel=1e-9)
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True


def test_non_uniform_batch_power_curve_alignment() -> None:
    """Non-uniform furnace profile aligns its high-power hold steps with cheapest hours."""
    # Profile: [20, 200, 200, 30] kW (4h)
    # Prices:  [100, 100, 10, 10, 100, 100] EUR/MWh
    # Starting at s=1 puts the two 200 kW steps on t=2 and t=3 (price 10)!
    # Cost(s=0) = (20*100 + 200*100 + 200*10 + 30*10)/1000 = 24.3 EUR
    # Cost(s=1) = (20*100 + 200*10  + 200*10 + 30*100)/1000 = 9.0 EUR
    # Cost(s=2) = (20*10  + 200*10  + 200*100 + 30*100)/1000 = 25.2 EUR
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [100.0, 100.0, 10.0, 10.0, 100.0, 100.0],
        "jobs": [
            {
                "job_id": "curing_oven",
                "duration_steps": 4,
                "power_kw": [20.0, 200.0, 200.0, 30.0],
                "release_step": 0,
                "deadline_step": 6,
            }
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    assert res["baseline"]["schedule"]["curing_oven"] == 0
    assert res["optimized"]["schedule"]["curing_oven"] == 1
    assert res["baseline_total_cost_eur"] == pytest.approx(24.3, rel=1e-9)
    assert res["optimized_total_cost_eur"] == pytest.approx(9.0, rel=1e-9)
    assert res["optimized"]["batch_load_kw"] == [0.0, 20.0, 200.0, 200.0, 30.0, 0.0]
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True


# ---------------------------------------------------------------------------
# Site power-cap serialization, EDF fallback & peak demand tariff
# ---------------------------------------------------------------------------
def test_site_power_cap_serializes_concurrent_batches() -> None:
    """Two 100 kW jobs serialize automatically under a 150 kW site power cap."""
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [50.0, 50.0, 50.0, 50.0, 10.0, 10.0],
        "base_load_kw": 20.0,
        "p_site_max_kw": 150.0,
        "jobs": [
            {
                "job_id": "mill_1",
                "duration_steps": 2,
                "power_kw": 100.0,
                "release_step": 0,
                "deadline_step": 6,
            },
            {
                "job_id": "mill_2",
                "duration_steps": 2,
                "power_kw": 100.0,
                "release_step": 0,
                "deadline_step": 6,
            },
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    assert max(res["baseline"]["total_load_kw"]) <= 150.0 + 1e-9
    assert max(res["optimized"]["total_load_kw"]) <= 150.0 + 1e-9
    # One job claims cheap steps [4, 6), the other takes [0, 2) or [2, 4) without overlapping
    s1 = res["optimized"]["schedule"]["mill_1"]
    s2 = res["optimized"]["schedule"]["mill_2"]
    assert s1 is not None and s2 is not None
    assert abs(s1 - s2) >= 2
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True


def test_site_power_cap_edf_fallback_and_infeasibility() -> None:
    """Baseline ASAP falls back to EDF when needed and raises ValueError when infeasible."""
    # Job loose: rel=0, deadline=5, dur=2, 100 kW
    # Job tight: rel=1, deadline=3, dur=2, 100 kW (MUST run at [1, 3))
    # Cap = 120 kW. If loose took [0, 2), tight could not fit in [1, 3)!
    # EDF places tight at [1, 3) and loose at [3, 5).
    res = schedule_industrial_batches(
        {
            "mode": "baseline_asap",
            "electricity_price_eur_per_mwh": [50.0] * 5,
            "p_site_max_kw": 120.0,
            "jobs": [
                {
                    "job_id": "loose",
                    "duration_steps": 2,
                    "power_kw": 100.0,
                    "release_step": 0,
                    "deadline_step": 5,
                },
                {
                    "job_id": "tight",
                    "duration_steps": 2,
                    "power_kw": 100.0,
                    "release_step": 1,
                    "deadline_step": 3,
                },
            ],
        }
    )
    assert res["schedule_feasible"] is True
    assert res["schedule"] == {"loose": 3, "tight": 1}

    # Infeasible: job needs 150 kW, cap is 120 kW
    with pytest.raises(ValueError, match="Site power cap infeasible"):
        schedule_industrial_batches(
            {
                "electricity_price_eur_per_mwh": [50.0] * 4,
                "p_site_max_kw": 120.0,
                "jobs": [
                    {
                        "job_id": "too_big",
                        "duration_steps": 2,
                        "power_kw": 150.0,
                        "release_step": 0,
                        "deadline_step": 4,
                    }
                ],
            }
        )

    # Infeasible: base_load_kw alone exceeds p_site_max_kw
    with pytest.raises(ValueError, match="Site power cap infeasible"):
        schedule_industrial_batches(
            {
                "electricity_price_eur_per_mwh": [50.0] * 4,
                "base_load_kw": [50.0, 130.0, 50.0, 50.0],
                "p_site_max_kw": 120.0,
                "jobs": [],
            }
        )


def test_peak_demand_tariff_staggers_batches_and_shaves_peak() -> None:
    """Peak demand tariff staggers parallel loads and avoids base-load peaks."""
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [50.0] * 6,
        "base_load_kw": [100.0, 100.0, 20.0, 20.0, 20.0, 20.0],
        "peak_tariff_eur_per_kw": 15.0,
        "jobs": [
            {
                "job_id": "press_1",
                "duration_steps": 2,
                "power_kw": 80.0,
                "release_step": 0,
                "deadline_step": 6,
            },
            {
                "job_id": "press_2",
                "duration_steps": 2,
                "power_kw": 80.0,
                "release_step": 0,
                "deadline_step": 6,
            },
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    # Baseline: both at [0, 2) on top of 100 kW base -> 260 kW peak!
    # Optimized: stagger at [2, 4) and [4, 6) on top of 20 kW base -> 100 kW peak!
    assert res["baseline"]["peak_demand_kw"] == pytest.approx(260.0)
    assert res["optimized"]["peak_demand_kw"] == pytest.approx(100.0)
    assert res["peak_demand_reduction_kw"] == pytest.approx(160.0)
    assert res["peak_tariff_savings_eur"] == pytest.approx(160.0 * 15.0, rel=1e-9)
    assert res["net_dr_value_eur"] == pytest.approx(160.0 * 15.0, rel=1e-9)
    assert res["cost_reconciled"] is True


def test_multi_mw_site_cap_exact_sum_avoids_ulp_false_infeasibility() -> None:
    """50 MW cap with 6 x (cap/6) jobs must succeed without float64 ULP false infeasibility."""
    cap = 50_000.0  # 50 MW; 1 ULP (~7.28e-12) > _ABS_TOL (1e-12)
    jobs_fixed = [
        {
            "job_id": f"j{i}",
            "duration_steps": 1,
            "power_kw": cap / 6.0,
            "release_step": 0,
            "deadline_step": 1,
        }
        for i in range(6)
    ]

    val = validate_industrial_batch_schedule(
        {
            "horizon_steps": 1,
            "p_site_max_kw": cap,
            "jobs": jobs_fixed,
            "schedule": {f"j{i}": 0 for i in range(6)},
        }
    )
    assert val["schedule_feasible"] is True
    assert val["violations"] == []

    for mode in ("baseline_asap", "optimized"):
        sched = schedule_industrial_batches(
            {
                "mode": mode,
                "electricity_price_eur_per_mwh": [50.0],
                "p_site_max_kw": cap,
                "jobs": jobs_fixed,
            }
        )
        assert sched["schedule_feasible"] is True
        assert sched["schedule"] == {f"j{i}": 0 for i in range(6)}
        assert sched["peak_demand_kw"] == pytest.approx(cap, rel=1e-12)

    ev = evaluate_industrial_dr(
        {
            "electricity_price_eur_per_mwh": [50.0],
            "p_site_max_kw": cap,
            "jobs": jobs_fixed,
        }
    )
    assert ev["schedule_feasible"] is True
    assert ev["cost_reconciled"] is True
    assert ev["baseline"]["peak_demand_kw"] == pytest.approx(cap, rel=1e-12)
    assert ev["optimized"]["peak_demand_kw"] == pytest.approx(cap, rel=1e-12)

    # Multi-step price shifting under tight 50 MW cap: all 6 jobs shift to cheaper step 1
    jobs_shift = [
        {
            "job_id": f"j{i}",
            "duration_steps": 1,
            "power_kw": cap / 6.0,
            "release_step": 0,
            "deadline_step": 2,
        }
        for i in range(6)
    ]
    ev_shift = evaluate_industrial_dr(
        {
            "electricity_price_eur_per_mwh": [100.0, 20.0],
            "p_site_max_kw": cap,
            "jobs": jobs_shift,
        }
    )
    assert ev_shift["schedule_feasible"] is True
    assert ev_shift["cost_reconciled"] is True
    assert ev_shift["optimized"]["schedule"] == {f"j{i}": 1 for i in range(6)}
    assert ev_shift["net_dr_value_eur"] == pytest.approx(
        50.0 * (100.0 - 20.0), rel=1e-9
    )


def test_multi_mw_coordinate_descent_peak_step_tracking() -> None:
    """Coordinate descent tracks tied multi-MW peak steps accurately despite float64 ULP drift."""
    peak_kw = 50_000.0
    # End-to-end 50 MW peak shaving with 6 x (50_000/6) jobs under a 50 MW site cap
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [50.0, 50.0, 50.0],
        "p_site_max_kw": peak_kw,
        "peak_tariff_eur_per_kw": 20.0,
        "jobs": [
            {
                "job_id": f"furnace_{i}",
                "duration_steps": 1,
                "power_kw": peak_kw / 6.0,
                "release_step": 0,
                "deadline_step": 3,
            }
            for i in range(6)
        ],
    }
    ev = evaluate_industrial_dr(params)
    assert ev["schedule_feasible"] is True
    assert ev["cost_reconciled"] is True
    assert ev["baseline"]["peak_demand_kw"] == pytest.approx(peak_kw, rel=1e-12)
    assert ev["optimized"]["peak_demand_kw"] == pytest.approx(peak_kw / 3.0, rel=1e-9)
    assert ev["peak_demand_reduction_kw"] == pytest.approx(
        2.0 * peak_kw / 3.0, rel=1e-9
    )

    # Direct coordinate-descent refinement starting from two tied ~50 MW peak steps whose
    # incremental sums drift by opposite float64 ULPs (+7.28e-12 vs -7.28e-12 > 1e-12).
    # Interleave job order and give step 2 a tiny energy-price edge so coordinate descent
    # breaks the 2-peak tie and balances all 100 MW evenly across all 3 steps.
    raw_jobs: list[dict[str, Any]] = []
    initial_schedule: dict[str, int | None] = {}
    for i in range(6):
        raw_jobs.append(
            {
                "job_id": f"a{i}",
                "duration_steps": 1,
                "power_kw": peak_kw / 6.0,
                "release_step": 0,
                "deadline_step": 3,
            }
        )
        initial_schedule[f"a{i}"] = 0
        for j in range(2):
            idx = 2 * i + j
            raw_jobs.append(
                {
                    "job_id": f"b{idx}",
                    "duration_steps": 1,
                    "power_kw": peak_kw / 12.0,
                    "release_step": 0,
                    "deadline_step": 3,
                }
            )
            initial_schedule[f"b{idx}"] = 1

    horizon = 3
    dag = mod._parse_jobs_and_dag(raw_jobs, horizon=horizon, dt_hours=1.0)
    components = mod._find_weakly_connected_components(dag)
    base_load = [0.0] * horizon
    c_eff = [50.0, 50.0, 49.9]
    ceff_prefix = [0.0, 50.0, 100.0, 149.9]
    refined = mod._refine_coordinate_descent(
        dag,
        components,
        initial_schedule,
        c_eff=c_eff,
        ceff_prefix=ceff_prefix,
        base_load_kw=base_load,
        baseline_batch_load=[peak_kw, peak_kw, 0.0],
        p_site_max_kw=[peak_kw] * horizon,
        step_dr_rate=[0.0] * horizon,
        step_dr_cap=[None] * horizon,
        has_dr_events=False,
        peak_tariff=20.0,
        dt_hours=1.0,
        dt_mwh=1e-3,
    )
    violations, _, total_load = mod._verify_schedule_internal(
        dag, refined, base_load, [peak_kw] * horizon, horizon
    )
    assert violations == []
    # Total load is 100 MW across 3 steps -> optimal balanced peak is 33.333... MW
    assert max(total_load) == pytest.approx(2.0 * peak_kw / 3.0, rel=1e-9)

    # Also test initial peak tie where fsum(11 * 50_000/11) = 50_000 - 7.28e-12 vs 50_000.0
    raw_jobs_ulp: list[dict[str, Any]] = []
    init_ulp: dict[str, int | None] = {}
    for i in range(11):
        raw_jobs_ulp.append(
            {
                "job_id": f"u{i}",
                "duration_steps": 1,
                "power_kw": peak_kw / 11.0,
                "release_step": 0,
                "deadline_step": 3,
            }
        )
        init_ulp[f"u{i}"] = 0
        if i < 6:
            raw_jobs_ulp.append(
                {
                    "job_id": f"v{i}",
                    "duration_steps": 1,
                    "power_kw": peak_kw / 6.0,
                    "release_step": 0,
                    "deadline_step": 3,
                }
            )
            init_ulp[f"v{i}"] = 1

    dag_ulp = mod._parse_jobs_and_dag(raw_jobs_ulp, horizon=horizon, dt_hours=1.0)
    comps_ulp = mod._find_weakly_connected_components(dag_ulp)
    c_eff_ulp = [50.0, 50.0, 49.9]
    ceff_prefix_ulp = [0.0, 50.0, 100.0, 149.9]
    refined_ulp = mod._refine_coordinate_descent(
        dag_ulp,
        comps_ulp,
        init_ulp,
        c_eff=c_eff_ulp,
        ceff_prefix=ceff_prefix_ulp,
        base_load_kw=base_load,
        baseline_batch_load=[peak_kw, peak_kw, 0.0],
        p_site_max_kw=[peak_kw] * horizon,
        step_dr_rate=[0.0] * horizon,
        step_dr_cap=[None] * horizon,
        has_dr_events=False,
        peak_tariff=20.0,
        dt_hours=1.0,
        dt_mwh=1e-3,
    )
    violations_ulp, _, total_load_ulp = mod._verify_schedule_internal(
        dag_ulp, refined_ulp, base_load, [peak_kw] * horizon, horizon
    )
    assert violations_ulp == []
    assert max(total_load_ulp) < peak_kw * 0.75


# ---------------------------------------------------------------------------
# DR event shifting, target cap, overlap & interruptible shedding
# ---------------------------------------------------------------------------
def test_dr_event_load_shifting_and_target_shed_cap() -> None:
    """Non-interruptible batch shifts out of DR window and settles against target_shed_kw."""
    # Flat price = 60 EUR/MWh. Baseline runs job (200 kW, 2h) at [0, 2), inside DR event [0, 2).
    # DR event pays 150 EUR/MWh up to target_shed_kw = 120 kW.
    # Shifting to [2, 4) saves 0 energy cost, earns 120 kW * 2h * 150/1000 = 36 EUR!
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [60.0, 60.0, 60.0, 60.0],
        "dr_events": [
            {
                "event_id": "gopacs_peak_1",
                "start_step": 0,
                "end_step": 2,
                "incentive_eur_per_mwh": 150.0,
                "target_shed_kw": 120.0,
            }
        ],
        "jobs": [
            {
                "job_id": "smelter",
                "duration_steps": 2,
                "power_kw": 200.0,
                "release_step": 0,
                "deadline_step": 4,
            }
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    assert res["baseline"]["schedule"]["smelter"] == 0
    assert res["optimized"]["schedule"]["smelter"] == 2
    assert res["shed_job_count"] == 0
    assert res["dr_incentive_eur"] == pytest.approx(36.0, rel=1e-9)
    assert res["net_dr_value_eur"] == pytest.approx(36.0, rel=1e-9)
    assert res["dr_event_results"][0]["curtailed_energy_kwh"] == pytest.approx(400.0)
    assert res["dr_event_results"][0]["eligible_curtailed_energy_kwh"] == pytest.approx(
        240.0
    )
    assert res["dr_event_results"][0]["peak_shed_kw"] == pytest.approx(200.0)
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True


def test_interruptible_shedding_threshold_and_successor_protection() -> None:
    """Interruptible job sheds iff shed_comp < avoided_cost + dr_incentive and no fixed successor."""
    # Job 1: locked in [0, 2) during DR event, interruptible, shed_comp = 120 EUR/MWh
    # Avoided energy = 80 EUR/MWh, DR incentive = 100 EUR/MWh -> 80+100 = 180 > 120 => SHED!
    # Job 2: locked in [0, 2), interruptible, shed_comp = 250 EUR/MWh > 180 => DO NOT SHED!
    # Job 3 -> Job 4: Job 3 is interruptible (cheap shed_comp = 10), Job 4 is NOT interruptible => DO NOT SHED Job 3!
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [80.0, 80.0, 80.0, 80.0],
        "dr_events": [
            {
                "event_id": "openadr_1",
                "start_step": 0,
                "end_step": 2,
                "incentive_eur_per_mwh": 100.0,
            }
        ],
        "jobs": [
            {
                "job_id": "shed_me",
                "duration_steps": 2,
                "power_kw": 100.0,
                "release_step": 0,
                "deadline_step": 2,
                "interruptible": True,
                "shed_compensation_eur_per_mwh": 120.0,
            },
            {
                "job_id": "keep_me_expensive_comp",
                "duration_steps": 2,
                "power_kw": 100.0,
                "release_step": 0,
                "deadline_step": 2,
                "interruptible": True,
                "shed_compensation_eur_per_mwh": 250.0,
            },
            {
                "job_id": "upstream_int",
                "duration_steps": 2,
                "power_kw": 100.0,
                "release_step": 0,
                "deadline_step": 2,
                "interruptible": True,
                "shed_compensation_eur_per_mwh": 10.0,
            },
            {
                "job_id": "downstream_fixed",
                "duration_steps": 2,
                "power_kw": 100.0,
                "release_step": 2,
                "deadline_step": 4,
                "predecessors": ["upstream_int"],
                "interruptible": False,
            },
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    opt_sched = res["optimized"]["schedule"]
    assert opt_sched["shed_me"] is None
    assert opt_sched["keep_me_expensive_comp"] == 0
    assert opt_sched["upstream_int"] == 0
    assert opt_sched["downstream_fixed"] == 2
    assert res["shed_job_count"] == 1
    assert res["shed_batch_energy_kwh"] == pytest.approx(200.0)
    # Net gain from shedding 0.2 MWh of shed_me:
    # energy_savings = 0.2 * 80 = 16, dr_incentive = 0.2 * 100 = 20, shed_comp = 0.2 * 120 = 24
    # net_dr_value = 16 + 20 - 24 = 12 EUR
    assert res["energy_cost_savings_eur"] == pytest.approx(16.0, rel=1e-9)
    assert res["dr_incentive_eur"] == pytest.approx(20.0, rel=1e-9)
    assert res["shed_compensation_eur"] == pytest.approx(24.0, rel=1e-9)
    assert res["net_dr_value_eur"] == pytest.approx(12.0, rel=1e-9)
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True


def test_interruptible_branching_subgraph_shedding_and_overlapping_dr_events() -> None:
    """Interruptible fork sheds atomically and overlapping DR events do not double-count."""
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [120.0, 120.0, 120.0, 120.0],
        "dr_events": [
            {
                "event_id": "low_ev",
                "start_step": 0,
                "end_step": 4,
                "incentive_eur_per_mwh": 50.0,
            },
            {
                "event_id": "high_ev",
                "start_step": 0,
                "end_step": 2,
                "incentive_eur_per_mwh": 150.0,
            },
        ],
        "jobs": [
            {
                "job_id": "root",
                "duration_steps": 2,
                "power_kw": 100.0,
                "release_step": 0,
                "deadline_step": 2,
                "interruptible": True,
                "shed_compensation_eur_per_mwh": 20.0,
            },
            {
                "job_id": "branch_1",
                "duration_steps": 2,
                "power_kw": 50.0,
                "release_step": 2,
                "deadline_step": 4,
                "predecessors": ["root"],
                "interruptible": True,
                "shed_compensation_eur_per_mwh": 20.0,
            },
            {
                "job_id": "branch_2",
                "duration_steps": 2,
                "power_kw": 50.0,
                "release_step": 2,
                "deadline_step": 4,
                "predecessors": ["root"],
                "interruptible": True,
                "shed_compensation_eur_per_mwh": 20.0,
            },
        ],
    }

    res = evaluate_industrial_dr(params)
    assert res["schedule_feasible"] is True
    assert res["optimized"]["schedule"] == {
        "root": None,
        "branch_1": None,
        "branch_2": None,
    }
    # Steps 0..2 won by high_ev (150 EUR/MWh on 200 kWh = 30 EUR)
    # Steps 2..4 won by low_ev (50 EUR/MWh on 200 kWh = 10 EUR)
    # No double-counting at steps 0..2!
    assert res["dr_incentive_eur"] == pytest.approx(40.0, rel=1e-9)
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True


def test_zero_price_zero_comp_does_not_unnecessarily_shed() -> None:
    """Interruptible job is kept running when shedding yields zero strict savings."""
    res = evaluate_industrial_dr(
        {
            "electricity_price_eur_per_mwh": [0.0, 0.0, 0.0, 0.0],
            "jobs": [
                {
                    "job_id": "j1",
                    "duration_steps": 2,
                    "power_kw": 100.0,
                    "release_step": 0,
                    "deadline_step": 4,
                    "interruptible": True,
                    "shed_compensation_eur_per_mwh": 0.0,
                }
            ],
        }
    )
    assert res["schedule_feasible"] is True
    assert res["shed_job_count"] == 0
    assert res["optimized"]["schedule"]["j1"] == 0


# ---------------------------------------------------------------------------
# Randomized multi-job DAG monotonicity & feasibility suite
# ---------------------------------------------------------------------------
def test_randomized_multi_job_dags_guaranteed_feasible_and_monotone() -> None:
    """Across 30 randomized DAGs, optimized is always feasible and <= baseline cost."""
    rng = random.Random(42)
    horizon = 24

    for trial in range(30):
        num_jobs = rng.randint(3, 8)
        prices = [round(rng.uniform(-20.0, 180.0), 2) for _ in range(horizon)]
        grid_ef = [round(rng.uniform(0.05, 0.65), 3) for _ in range(horizon)]
        base_load = [round(rng.uniform(10.0, 60.0), 1) for _ in range(horizon)]
        carbon_price = rng.choice([0.0, 50.0, 120.0])
        peak_tariff = rng.choice([0.0, 2.0, 10.0])

        # Build a guaranteed-feasible random DAG with generous deadlines
        jobs: list[dict[str, Any]] = []
        est_map: dict[str, int] = {}
        ef_map: dict[str, int] = {}
        for i in range(num_jobs):
            jid = f"t{trial}_j{i}"
            dur = rng.randint(1, 3)
            # Choose up to 2 predecessors from earlier jobs that leave room
            possible_preds = [
                f"t{trial}_j{p}"
                for p in range(i)
                if ef_map[f"t{trial}_j{p}"] + dur <= horizon
            ]
            preds: list[str] = []
            if possible_preds and rng.random() < 0.65:
                k = rng.randint(1, min(2, len(possible_preds)))
                preds = rng.sample(possible_preds, k)

            pred_ef = max((ef_map[p] for p in preds), default=0)
            max_rel = max(pred_ef, horizon - dur)
            rel = rng.randint(pred_ef, min(pred_ef + 3, max_rel))
            min_dl = rel + dur
            dl = rng.randint(min_dl, horizon)

            if rng.random() < 0.35:
                power: float | list[float] = [
                    round(rng.uniform(10.0, 80.0), 1) for _ in range(dur)
                ]
            else:
                power = round(rng.uniform(10.0, 80.0), 1)

            interruptible = rng.random() < 0.3
            shed_comp = round(rng.uniform(20.0, 250.0), 1) if interruptible else 0.0

            jobs.append(
                {
                    "job_id": jid,
                    "duration_steps": dur,
                    "power_kw": power,
                    "release_step": rel,
                    "deadline_step": dl,
                    "predecessors": preds,
                    "interruptible": interruptible,
                    "shed_compensation_eur_per_mwh": shed_comp,
                }
            )
            est_map[jid] = rel
            ef_map[jid] = rel + dur

        # Compute baseline first without tight cap, then set a realistic cap above baseline peak
        # on half the trials to test active cap enforcement without making trials infeasible.
        dr_events: list[dict[str, Any]] = []
        if rng.random() < 0.6:
            ev_s = rng.randint(0, horizon - 4)
            dr_events.append(
                {
                    "event_id": f"ev_{trial}",
                    "start_step": ev_s,
                    "end_step": ev_s + rng.randint(1, 4),
                    "incentive_eur_per_mwh": round(rng.uniform(40.0, 200.0), 1),
                    "target_shed_kw": (
                        round(rng.uniform(30.0, 150.0), 1)
                        if rng.random() < 0.5
                        else None
                    ),
                }
            )

        base_probe = schedule_industrial_batches(
            {
                "mode": "baseline_asap",
                "electricity_price_eur_per_mwh": prices,
                "grid_ef_kg_per_kwh": grid_ef,
                "base_load_kw": base_load,
                "jobs": jobs,
            }
        )
        p_cap = base_probe["peak_demand_kw"] + 1e-6 if rng.random() < 0.5 else None

        params: dict[str, Any] = {
            "electricity_price_eur_per_mwh": prices,
            "grid_ef_kg_per_kwh": grid_ef,
            "carbon_price_eur_per_tco2": carbon_price,
            "peak_tariff_eur_per_kw": peak_tariff,
            "base_load_kw": base_load,
            "p_site_max_kw": p_cap,
            "dr_events": dr_events,
            "jobs": jobs,
        }

        res = evaluate_industrial_dr(params)
        assert res["schedule_feasible"] is True
        assert res["energy_reconciled"] is True
        assert res["cost_reconciled"] is True
        assert res["optimized_total_cost_eur"] <= res["baseline_total_cost_eur"] + 1e-6
        assert res["net_dr_value_eur"] >= -1e-6

        # Independently verify BOTH schedules
        for label in ("baseline", "optimized"):
            check = validate_industrial_batch_schedule(
                {
                    "horizon_steps": horizon,
                    "jobs": jobs,
                    "base_load_kw": base_load,
                    "p_site_max_kw": p_cap,
                    "schedule": res[label]["schedule"],
                }
            )
            assert check["schedule_feasible"] is True, (
                f"Trial {trial} {label} violations: {check['violations']}"
            )


# ---------------------------------------------------------------------------
# 8,760h annual scaling & exact conservation test
# ---------------------------------------------------------------------------
def test_annual_8760h_multi_batch_scaling_and_conservation() -> None:
    """365 daily 3-job precedence cycles (1,095 jobs) across 8,760h solve cleanly and fast."""
    horizon = 8760
    prices = [
        65.0 + 45.0 * math.sin(2.0 * math.pi * ((h % 24) - 6) / 24.0)
        for h in range(horizon)
    ]
    grid_ef = [
        0.30 + 0.15 * math.cos(2.0 * math.pi * ((h % 24) - 13) / 24.0)
        for h in range(horizon)
    ]
    base_load = [
        100.0 + 40.0 * (1.0 if 8 <= (h % 24) < 18 else 0.0) for h in range(horizon)
    ]

    jobs: list[dict[str, Any]] = []
    for day in range(365):
        day_start = day * 24
        day_end = day_start + 24
        j1 = f"d{day}_prep"
        j2 = f"d{day}_cook"
        j3 = f"d{day}_cool"
        jobs.extend(
            [
                {
                    "job_id": j1,
                    "duration_steps": 2,
                    "power_kw": 60.0,
                    "release_step": day_start,
                    "deadline_step": day_end,
                },
                {
                    "job_id": j2,
                    "duration_steps": 3,
                    "power_kw": [80.0, 150.0, 100.0],
                    "release_step": day_start,
                    "deadline_step": day_end,
                    "predecessors": [j1],
                },
                {
                    "job_id": j3,
                    "duration_steps": 2,
                    "power_kw": 40.0,
                    "release_step": day_start,
                    "deadline_step": day_end,
                    "predecessors": [j2],
                },
            ]
        )

    dr_events = [
        {
            "event_id": f"winter_dr_{k}",
            "start_step": k * 720 + 2,
            "end_step": k * 720 + 5,
            "incentive_eur_per_mwh": 180.0,
            "target_shed_kw": 120.0,
        }
        for k in range(10)
    ]

    t0 = time.perf_counter()
    res = evaluate_industrial_dr(
        {
            "horizon_steps": horizon,
            "electricity_price_eur_per_mwh": prices,
            "grid_ef_kg_per_kwh": grid_ef,
            "carbon_price_eur_per_tco2": 85.0,
            "peak_tariff_eur_per_kw": 12.0,
            "base_load_kw": base_load,
            "p_site_max_kw": 350.0,
            "dr_events": dr_events,
            "jobs": jobs,
        }
    )
    elapsed = time.perf_counter() - t0

    # Generous CI-safe ceiling (coverage.py instrumentation on shared runners adds 5-10x overhead)
    assert elapsed < 30.0, f"8,760h annual schedule took too long: {elapsed:.3f}s"
    assert res["schedule_feasible"] is True
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True
    assert res["shed_job_count"] == 0
    # Each day: 2*60 + (80+150+100) + 2*40 = 120 + 330 + 80 = 530 kWh -> 365 * 530 = 193,450 kWh
    assert res["baseline_batch_energy_kwh"] == pytest.approx(193450.0, rel=1e-9)
    assert res["optimized_batch_energy_kwh"] == pytest.approx(193450.0, rel=1e-9)
    assert res["net_dr_value_eur"] > 0.0
    assert res["optimized_total_cost_eur"] < res["baseline_total_cost_eur"]


# ---------------------------------------------------------------------------
# Direct schedule_industrial_batches mode parity & adversarial input validation
# ---------------------------------------------------------------------------
def test_schedule_industrial_batches_modes_match_evaluate() -> None:
    """Direct schedule_industrial_batches calls match evaluate_industrial_dr exactly."""
    params: dict[str, Any] = {
        "electricity_price_eur_per_mwh": [100.0, 90.0, 20.0, 30.0],
        "jobs": [
            {
                "job_id": "j1",
                "duration_steps": 2,
                "power_kw": 50.0,
                "release_step": 0,
                "deadline_step": 4,
            }
        ],
    }
    eval_res = evaluate_industrial_dr(params)
    base_res = schedule_industrial_batches({**params, "mode": "baseline_asap"})
    opt_res = schedule_industrial_batches({**params, "mode": "optimized"})

    assert base_res == eval_res["baseline"]
    assert opt_res == eval_res["optimized"]

    with pytest.raises(ValueError, match="mode"):
        schedule_industrial_batches({**params, "mode": "greedy_invalid"})


@pytest.mark.parametrize(
    "bad_params",
    [
        "not_a_dict",
        {"jobs": []},  # missing horizon_steps and no series
        {"horizon_steps": 0, "jobs": []},
        {"horizon_steps": True, "jobs": []},
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0, 20.0],
            "jobs": [],
        },
        {
            "electricity_price_eur_per_mwh": [10.0, 20.0],
            "base_load_kw": [1.0, 2.0, 3.0],
            "jobs": [],
        },
        {
            "electricity_price_eur_per_mwh": [],
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "dt_hours": 0.0,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "dt_hours": float("nan"),
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "dt_hours": True,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0, float("inf"), 10.0, 10.0],
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0, float("-inf"), 10.0, 10.0],
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0, True, 10.0, 10.0],
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": None,
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "grid_ef_kg_per_kwh": -0.1,
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "carbon_price_eur_per_tco2": -5.0,
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "peak_tariff_eur_per_kw": float("nan"),
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "base_load_kw": -1.0,
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "p_site_max_kw": float("inf"),
            "jobs": [],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": "not_a_list",
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [{"job_id": "   ", "duration_steps": 1, "power_kw": 10.0}],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [{"job_id": "j1", "duration_steps": 0, "power_kw": 10.0}],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [{"job_id": "j1", "duration_steps": True, "power_kw": 10.0}],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [{"job_id": "j1", "duration_steps": 2, "power_kw": -10.0}],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [{"job_id": "j1", "duration_steps": 2, "power_kw": [10.0]}],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [
                {
                    "job_id": "j1",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "predecessors": "bad",
                }
            ],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [
                {
                    "job_id": "j1",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "predecessors": [""],
                }
            ],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [
                {
                    "job_id": "j1",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "interruptible": "yes",
                }
            ],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [
                {
                    "job_id": "j1",
                    "duration_steps": 1,
                    "power_kw": 10.0,
                    "shed_compensation_eur_per_mwh": -1.0,
                }
            ],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [],
            "dr_events": "not_a_list",
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [],
            "dr_events": [{"event_id": "", "start_step": 0, "end_step": 2}],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [],
            "dr_events": [
                {"event_id": "dup", "start_step": 0, "end_step": 1},
                {"event_id": "dup", "start_step": 1, "end_step": 2},
            ],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [],
            "dr_events": [
                {"start_step": 2, "end_step": 2, "incentive_eur_per_mwh": 10.0}
            ],
        },
        {
            "horizon_steps": 4,
            "electricity_price_eur_per_mwh": [10.0] * 4,
            "jobs": [],
            "dr_events": [
                {"start_step": 0, "end_step": 2, "incentive_eur_per_mwh": -5.0}
            ],
        },
    ],
)
def test_adversarial_inputs_rejected(bad_params: Any) -> None:
    with pytest.raises(ValueError):
        schedule_industrial_batches(bad_params)


def test_validate_schedule_rejects_malformed_schedule_types() -> None:
    base = {
        "horizon_steps": 4,
        "jobs": [{"job_id": "j1", "duration_steps": 1, "power_kw": 10.0}],
    }
    with pytest.raises(ValueError, match="must be a dict"):
        validate_industrial_batch_schedule({**base, "schedule": [0]})
    with pytest.raises(ValueError, match="must be strings"):
        validate_industrial_batch_schedule({**base, "schedule": {1: 0}})
    with pytest.raises(ValueError, match="bool is not allowed"):
        validate_industrial_batch_schedule({**base, "schedule": {"j1": True}})
    with pytest.raises(ValueError, match="must be an int or None"):
        validate_industrial_batch_schedule({**base, "schedule": {"j1": 1.5}})
