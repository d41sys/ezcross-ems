"""Unit tests for the pure Type-1 Wasserstein DRO dispatch calculation engine."""

from __future__ import annotations

import math
from typing import Any

import pytest

from app.services.calculations.stochastic_dispatch import solve_stochastic_dispatch
from app.services.calculations.wasserstein_dro_dispatch import (
    compute_wasserstein_radius_frontier,
    evaluate_out_of_sample_shift,
    solve_wasserstein_dro_dispatch,
)


def _asymmetric_brp_payload(
    *,
    wasserstein_radius_kwh: float = 10.0,
    risk_aversion: float = 0.0,
    cvar_alpha: float = 0.90,
    support_margin_kw: float = 12.0,
) -> dict[str, Any]:
    """Asymmetric EU BRP deficit-penalty 8-step scenario fixture with BESS & PV."""
    da_imp = [0.10, 0.11, 0.12, 0.14, 0.15, 0.16, 0.13, 0.11]
    da_exp = [0.09, 0.10, 0.11, 0.13, 0.14, 0.15, 0.12, 0.10]
    imb_def = [0.32, 0.34, 0.38, 0.44, 0.46, 0.42, 0.36, 0.30]
    imb_sur = [0.03, 0.03, 0.04, 0.05, 0.05, 0.04, 0.03, 0.03]

    return {
        "dt_hours": 1.0,
        "grid_import_limit_kw": 120.0,
        "grid_export_limit_kw": 80.0,
        "da_import_price_eur_per_kwh": da_imp,
        "da_export_price_eur_per_kwh": da_exp,
        "imb_deficit_price_eur_per_kwh": imb_def,
        "imb_surplus_price_eur_per_kwh": imb_sur,
        "battery": {
            "capacity_kwh": 60.0,
            "max_charge_kw": 25.0,
            "max_discharge_kw": 25.0,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "soc_min_fraction": 0.10,
            "soc_max_fraction": 0.90,
            "initial_soc_fraction": 0.50,
            "terminal_soc_mode": "at_least_initial",
            "degradation_eur_per_kwh": 0.01,
        },
        "risk_aversion": risk_aversion,
        "cvar_alpha": cvar_alpha,
        "wasserstein_radius_kwh": wasserstein_radius_kwh,
        "support_margin_kw": support_margin_kw,
        "scenarios": [
            {
                "scenario_id": "sunny_low",
                "probability": 0.30,
                "demand_kw": [18.0, 22.0, 26.0, 28.0, 26.0, 24.0, 22.0, 18.0],
                "pv_kw": [0.0, 4.0, 14.0, 24.0, 22.0, 12.0, 2.0, 0.0],
            },
            {
                "scenario_id": "nominal",
                "probability": 0.45,
                "demand_kw": [20.0, 25.0, 30.0, 32.0, 30.0, 28.0, 25.0, 20.0],
                "pv_kw": [0.0, 2.0, 10.0, 16.0, 15.0, 8.0, 1.0, 0.0],
            },
            {
                "scenario_id": "overcast_high",
                "probability": 0.25,
                "demand_kw": [23.0, 29.0, 35.0, 38.0, 36.0, 33.0, 29.0, 23.0],
                "pv_kw": [0.0, 0.5, 4.0, 6.0, 5.0, 2.0, 0.0, 0.0],
            },
        ],
        "out_of_sample_shift": {
            "mean_shift_kw": 3.5,
            "variance_scale": 1.30,
            "tail_spike_kw": 12.0,
            "tail_probability": 0.25,
            "n_test_scenarios": 24,
            "seed": 17,
        },
    }


@pytest.mark.parametrize("risk_aversion", [0.0, 0.5, 1.0])
def test_exact_parity_with_stochastic_dispatch_at_zero_radius(
    risk_aversion: float,
) -> None:
    payload = _asymmetric_brp_payload(
        wasserstein_radius_kwh=0.0,
        risk_aversion=risk_aversion,
        cvar_alpha=0.80,
    )
    # Strip W-DRO-only fields for stochastic_dispatch.py call
    saa_payload = {
        k: v
        for k, v in payload.items()
        if k
        not in {"wasserstein_radius_kwh", "support_margin_kw", "out_of_sample_shift"}
    }
    ref = solve_stochastic_dispatch(saa_payload)
    wdro = solve_wasserstein_dro_dispatch(payload)

    assert wdro["status"] == "optimal"
    assert wdro["baseline_delta"]["all_physics_bounds_respected"] is True
    assert math.isclose(
        wdro["baseline_delta"]["in_sample_worst_case_cost_eur"],
        ref["objective_eur"],
        rel_tol=1e-6,
        abs_tol=1e-6,
    )
    assert math.isclose(
        wdro["wdro_solution"]["in_sample_expected_cost_eur"],
        ref["expected_cost_eur"],
        rel_tol=1e-6,
        abs_tol=1e-6,
    )
    assert math.isclose(
        wdro["wdro_solution"]["in_sample_cvar_alpha_eur"],
        ref["cvar_eur"],
        rel_tol=1e-6,
        abs_tol=1e-6,
    )
    assert wdro["baseline_delta"]["da_hedge_shift_kwh"] == pytest.approx(0.0, abs=1e-6)
    assert wdro["baseline_delta"]["price_of_robustness_eur"] == pytest.approx(
        0.0, abs=1e-6
    )


def test_wdro_non_degenerate_da_hedge_shift_and_oos_tail_reduction() -> None:
    payload = _asymmetric_brp_payload(
        wasserstein_radius_kwh=12.0,
        risk_aversion=0.0,
    )
    res = solve_wasserstein_dro_dispatch(payload)
    delta = res["baseline_delta"]

    # W-DRO must actively hedge upward in DA under asymmetric deficit penalty (never a constant shift!)
    assert delta["da_hedge_shift_kwh"] > 1.0
    assert delta["price_of_robustness_eur"] >= 0.0
    assert delta["in_sample_worst_case_cost_eur"] > delta["in_sample_nominal_cost_eur"]
    assert delta["all_physics_bounds_respected"] is True

    # Under upward mean shift + cloud-drop tail spikes, W-DRO cuts tail risk vs deterministic P50 and SAA
    assert delta["oos_cvar95_vs_p50_delta_eur"] < 0.0
    assert delta["tail_cost_reduction_vs_p50_pct"] > 0.0
    assert delta["oos_cvar95_vs_saa_delta_eur"] <= 0.0

    # Schedule arrays differ non-trivially from SAA
    saa_net = res["empirical_saa_baseline"]["first_stage"]["da_net_kw"]
    wdro_net = res["wdro_solution"]["first_stage"]["da_net_kw"]
    max_diff = max(abs(a - b) for a, b in zip(wdro_net, saa_net, strict=True))
    assert max_diff > 0.5


def test_wasserstein_radius_frontier_monotonicity_and_recommendation() -> None:
    payload = _asymmetric_brp_payload(wasserstein_radius_kwh=0.0)
    payload["radii_kwh"] = [0.0, 2.0, 6.0, 12.0, 25.0, 50.0]

    frontier = compute_wasserstein_radius_frontier(payload)
    assert frontier["status"] == "optimal"
    assert frontier["monotonicity_verified"] is True
    pts = frontier["points"]
    assert len(pts) == 6
    assert [p["radius_kwh"] for p in pts] == [0.0, 2.0, 6.0, 12.0, 25.0, 50.0]

    # Worst-case objective must be monotonically non-decreasing; dual lambda non-increasing
    for i in range(1, len(pts)):
        assert (
            pts[i]["worst_case_objective_eur"]
            >= pts[i - 1]["worst_case_objective_eur"] - 1e-6
        )
        assert (
            pts[i]["dual_lambda_eur_per_kwh"]
            <= pts[i - 1]["dual_lambda_eur_per_kwh"] + 1e-6
        )
        assert pts[i]["all_physics_bounds_respected"] is True

    # Non-zero radius should be strictly beneficial on shifted tail stress
    assert frontier["recommended_radius_kwh"] > 0.0
    min_cvar = min(p["oos_cvar95_eur"] for p in pts)
    assert frontier["recommended_point"]["oos_cvar95_eur"] == pytest.approx(
        min_cvar, rel=1e-6
    )


def test_negative_price_battery_mutual_exclusion_and_demand_charge() -> None:
    payload = _asymmetric_brp_payload(wasserstein_radius_kwh=5.0)
    payload["da_import_price_eur_per_kwh"] = [
        -0.15,
        -0.10,
        0.12,
        0.14,
        0.15,
        0.16,
        0.13,
        0.11,
    ]
    payload["da_export_price_eur_per_kwh"] = [
        -0.20,
        -0.15,
        0.11,
        0.13,
        0.14,
        0.15,
        0.12,
        0.10,
    ]
    payload["imb_surplus_price_eur_per_kwh"] = [
        -0.25,
        -0.20,
        0.04,
        0.05,
        0.05,
        0.04,
        0.03,
        0.03,
    ]
    payload["demand_charge_eur_per_kw"] = 1.5

    res = solve_wasserstein_dro_dispatch(payload)
    assert res["baseline_delta"]["all_physics_bounds_respected"] is True
    for scen in res["wdro_solution"]["scenarios"]:
        for ch, dis in zip(
            scen["battery_charge_kw"], scen["battery_discharge_kw"], strict=True
        ):
            assert not (ch > 1e-6 and dis > 1e-6)


def test_support_bounds_respect_night_nonnegativity_and_explicit_override() -> None:
    payload = _asymmetric_brp_payload(
        wasserstein_radius_kwh=8.0, support_margin_kw=30.0
    )
    res = solve_wasserstein_dro_dispatch(payload)
    # Step 0 and Step 7 have pv_kw == 0 across all scenarios => net_load_min_kw >= 0
    assert res["support_bounds"]["net_load_min_kw"][0] >= 0.0
    assert res["support_bounds"]["net_load_min_kw"][7] >= 0.0

    # Explicit override that encloses empirical scenarios succeeds
    payload["net_load_min_kw"] = [-5.0] * 8
    payload["net_load_max_kw"] = [50.0] * 8
    res_explicit = solve_wasserstein_dro_dispatch(payload)
    assert res_explicit["support_bounds"]["net_load_min_kw"] == [-5.0] * 8
    assert res_explicit["support_bounds"]["net_load_max_kw"] == [50.0] * 8


def test_evaluate_out_of_sample_shift_is_deterministic() -> None:
    payload = _asymmetric_brp_payload(wasserstein_radius_kwh=6.0)
    sol = solve_wasserstein_dro_dispatch(payload)
    eval_payload = dict(payload)
    eval_payload["da_buy_kw"] = sol["wdro_solution"]["first_stage"]["da_buy_kw"]
    eval_payload["da_sell_kw"] = sol["wdro_solution"]["first_stage"]["da_sell_kw"]

    ev1 = evaluate_out_of_sample_shift(eval_payload)
    ev2 = evaluate_out_of_sample_shift(eval_payload)
    assert ev1 == ev2
    assert ev1["metrics"]["cvar95_eur"] == pytest.approx(
        sol["wdro_solution"]["oos_cvar95_eur"], rel=1e-9
    )


def test_validation_rejects_invalid_inputs() -> None:
    base = _asymmetric_brp_payload()

    bad_radius = dict(base, wasserstein_radius_kwh=-1.0)
    with pytest.raises(ValueError, match="wasserstein_radius_kwh"):
        solve_wasserstein_dro_dispatch(bad_radius)

    bad_support_order = dict(base, net_load_max_kw=[5.0] * 8)
    with pytest.raises(ValueError, match="exceeds net_load_max_kw"):
        solve_wasserstein_dro_dispatch(bad_support_order)

    bad_support_enclose = dict(base, net_load_max_kw=[15.0] * 8)
    with pytest.raises(ValueError, match="enclose empirical"):
        solve_wasserstein_dro_dispatch(bad_support_enclose)

    bad_radii = dict(base, radii_kwh=[-0.5, 1.0])
    with pytest.raises(ValueError, match="radii_kwh"):
        compute_wasserstein_radius_frontier(bad_radii)

    bad_shift = dict(base, out_of_sample_shift={"variance_scale": 0.0})
    with pytest.raises(ValueError, match="variance_scale"):
        solve_wasserstein_dro_dispatch(bad_shift)


def test_module_is_strictly_pure_no_framework_or_db_imports() -> None:
    import ast
    from pathlib import Path

    mod_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "wasserstein_dro_dispatch.py"
    )
    tree = ast.parse(mod_path.read_text(encoding="utf-8"))
    forbidden_roots = {
        "sqlalchemy",
        "fastapi",
        "pydantic",
        "httpx",
        "requests",
        "os",
        "pathlib",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in forbidden_roots, f"Forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            assert root not in forbidden_roots, f"Forbidden from-import: {node.module}"
            assert not node.module.startswith("app.models"), (
                f"Forbidden DB model import: {node.module}"
            )
            assert not node.module.startswith("app.repositories"), (
                f"Forbidden repo import: {node.module}"
            )
