"""Unit tests for StudyPipelineService, dual site-model adapter, and JS/Python replay parity."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from app.schemas.study_pipeline import (
    PortfolioScorecardRequest,
    PortfolioScorecardScenarioInput,
    ReplayVerifyRequest,
    SamplePresetId,
    StudyPipelineRunRequest,
)
from app.services.calculations import site_model_v1, site_validation
from app.services.study_pipeline_service import (
    StudyPipelineService,
    _build_dual_site_models,
    _execute_resolved_pipeline,
    canonicalize_json_numbers,
)


def _simulate_browser_json_roundtrip(obj: Any) -> Any:
    """Simulate JS JSON.parse(JSON.stringify(obj)) where 100.0 becomes 100."""
    raw = json.dumps(canonicalize_json_numbers(obj), allow_nan=False)
    return json.loads(raw)


def _convert_ints_to_floats_except_bool(obj: Any) -> Any:
    """Force integral ints inside nested dicts/lists into floats (100 -> 100.0)."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, int):
        return float(obj)
    if isinstance(obj, list):
        return [_convert_ints_to_floats_except_bool(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _convert_ints_to_floats_except_bool(v) for k, v in obj.items()}
    return obj


def test_canonicalize_json_numbers_preserves_bool_and_normalizes_integral_floats() -> (
    None
):
    payload = {
        "flag_true": True,
        "flag_false": False,
        "zero_neg": -0.0,
        "whole_float": 100.0,
        "frac_float": 100.25,
        "nested": [{"x": 60.0, "y": 0.95}],
    }
    normalized = canonicalize_json_numbers(payload)
    assert normalized["flag_true"] is True
    assert normalized["flag_false"] is False
    assert normalized["zero_neg"] == 0 and isinstance(normalized["zero_neg"], int)
    assert normalized["whole_float"] == 100 and isinstance(
        normalized["whole_float"], int
    )
    assert normalized["frac_float"] == 100.25
    assert normalized["nested"][0]["x"] == 60 and isinstance(
        normalized["nested"][0]["x"], int
    )
    assert normalized["nested"][0]["y"] == 0.95


def test_dual_site_model_adapter_passes_both_validators_across_asset_types() -> None:
    raw_assets = [
        {
            "id": "pv-1",
            "name": "PV Array",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 200.0,
            "efficiency": 0.96,
            "curtailment_allowed": True,
        },
        {
            "id": "bess-1",
            "name": "Battery",
            "asset_type": "BATTERY",
            "capacity_kw": 120.0,
            "storage_kwh": 320.0,
            "efficiency": 0.92,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.5,
        },
        {
            "id": "ev-1",
            "name": "EV Plaza",
            "asset_type": "EV_CHARGER",
            "capacity_kw": 66.0,
            "connector_count": 6,
            "efficiency": 0.94,
        },
        {
            "id": "hp-1",
            "name": "Heat Pump",
            "asset_type": "HEAT_PUMP",
            "capacity_kw": 50.0,
            "thermal_capacity_kw": 170.0,
            "cop": 3.4,
        },
        {
            "id": "tes-1",
            "name": "Thermal Tank",
            "asset_type": "THERMAL_STORAGE",
            "capacity_kw": 80.0,
            "storage_kwh": 240.0,
            "efficiency": 0.95,
        },
        {
            "id": "bldg-1",
            "name": "Office Wing",
            "asset_type": "BUILDING",
            "capacity_kw": 90.0,
            "floor_area_m2": 3200.0,
        },
    ]

    v1_model, sv_model = _build_dual_site_models(
        site_id="test-dual-site",
        site_name="Test Dual Adapter Site",
        country="NL",
        grid_import_limit_kw=500.0,
        grid_export_limit_kw=250.0,
        raw_assets=raw_assets,
        annual_elec_kwh=450_000.0,
        annual_heat_kwh=180_000.0,
    )

    v1_result = site_model_v1.validate_site_model(v1_model)
    sv_result = site_validation.validate_site_model(sv_model)

    assert v1_result["valid"] is True, v1_result["errors"]
    assert sv_result["valid"] is True, sv_result["issues"]
    # Verify site_model_v1 uses percentage params while site_validation uses flat fractions
    v1_bess = next(a for a in v1_model["assets"] if a["id"] == "bess-1")
    sv_bess = next(a for a in sv_model["assets"] if a["id"] == "bess-1")
    assert v1_bess["params"]["soc_min_pct"] == 10
    assert v1_bess["params"]["round_trip_efficiency_pct"] == 92
    assert sv_bess["min_soc"] == 0.1
    assert sv_bess["efficiency"] == 0.92
    # BUILDING mapped cleanly to ELECTRICITY_DEMAND in site_validation
    sv_bldg = next(a for a in sv_model["assets"] if a["id"] == "bldg-1")
    assert sv_bldg["asset_type"] == "ELECTRICITY_DEMAND"


@pytest.mark.parametrize(
    "preset_id",
    [
        "nl_office_pv_bess",
        "nl_congested_zero_export",
        "se_campus_multi_energy",
        "be_living_lab_lec",
    ],
)
@pytest.mark.asyncio
async def test_all_sample_presets_execute_cleanly_and_verify_replay(
    preset_id: SamplePresetId,
) -> None:
    req = StudyPipelineRunRequest(
        sample_preset=preset_id,
        horizon_hours=48,
        seed=42,
    )
    spec = await StudyPipelineService._resolve_request_to_spec(
        db=None,  # type: ignore[arg-type]
        user_id=1,
        request=req,
    )
    res, _ = _execute_resolved_pipeline(spec)

    assert res.is_sample is True
    assert res.sample_label is not None and "Sample scenario" in res.sample_label
    assert len(res.pipeline_stages) == 6
    assert res.site_validation.overall_valid is True
    assert res.site_validation.site_model_v1_valid is True
    assert res.site_validation.site_validation_valid is True
    assert res.dispatch_comparison.all_invariants_ok is True

    # Verify zero-export compliance on congested preset
    if preset_id == "nl_congested_zero_export":
        assert res.site_validation.grid_export_limit_kw == 0.0
        assert res.dispatch_comparison.baseline.summary["zero_export_violations"] == 0
        for cand in res.dispatch_comparison.candidates:
            assert cand.summary["zero_export_violations"] == 0
            assert cand.summary["total_grid_export_kwh"] <= 1e-6

    # Verify tariff reconciliation and BESS energy balance
    for strat in [
        res.dispatch_comparison.baseline,
        *res.dispatch_comparison.candidates,
    ]:
        assert strat.tariff_bill["reconciliation"]["all_reconciled"] is True
        assert abs(float(strat.summary["bess_energy_balance_error_kwh"])) <= 1e-6

    # Verify browser JSON.stringify integer-coercion parity on replay-verify
    pkg_dict = res.study_package.model_dump()
    js_roundtripped_pkg = _simulate_browser_json_roundtrip(pkg_dict)
    verify_js = StudyPipelineService.verify_replay(
        ReplayVerifyRequest(study_package=js_roundtripped_pkg)
    )
    assert verify_js.signature_valid is True
    assert verify_js.fingerprint_matches is True
    assert verify_js.results_identical is True
    assert verify_js.max_numeric_diff == 0.0

    # Also verify reverse float-coercion parity (100 -> 100.0) in replay_spec
    floatified_pkg = copy.deepcopy(pkg_dict)
    floatified_pkg["replay_spec"] = _convert_ints_to_floats_except_bool(
        floatified_pkg["replay_spec"]
    )
    # Restore integer fields expected by build_study_manifest (seed, horizon_hours, etc.)
    floatified_pkg["replay_spec"]["seed"] = int(pkg_dict["replay_spec"]["seed"])
    floatified_pkg["replay_spec"]["horizon_hours"] = int(
        pkg_dict["replay_spec"]["horizon_hours"]
    )
    floatified_pkg["replay_spec"]["start_hour"] = int(
        pkg_dict["replay_spec"]["start_hour"]
    )
    floatified_pkg["replay_spec"]["lookahead_steps"] = int(
        pkg_dict["replay_spec"]["lookahead_steps"]
    )
    floatified_pkg["replay_spec"]["building_count"] = int(
        pkg_dict["replay_spec"]["building_count"]
    )
    floatified_pkg["replay_spec"]["project_lifetime_years"] = int(
        pkg_dict["replay_spec"]["project_lifetime_years"]
    )
    verify_float = StudyPipelineService.verify_replay(
        ReplayVerifyRequest(study_package=floatified_pkg)
    )
    assert verify_float.signature_valid is True
    assert verify_float.fingerprint_matches is True
    assert verify_float.results_identical is True
    assert verify_float.max_numeric_diff == 0.0


@pytest.mark.asyncio
async def test_replay_verify_detects_tampered_signature_and_mutated_params() -> None:
    req = StudyPipelineRunRequest(
        sample_preset="nl_office_pv_bess",
        horizon_hours=48,
        seed=7,
    )
    spec = await StudyPipelineService._resolve_request_to_spec(
        db=None,  # type: ignore[arg-type]
        user_id=1,
        request=req,
    )
    res, _ = _execute_resolved_pipeline(spec)
    pkg = res.study_package.model_dump()

    # 1. Tampered HMAC signature
    tampered_sig = StudyPipelineService.verify_replay(
        ReplayVerifyRequest(
            study_package=pkg,
            signature_hmac_sha256="0" * 64,
        )
    )
    assert tampered_sig.signature_valid is False
    assert tampered_sig.fingerprint_matches is True

    # 2. Mutated replay parameter (seed changed)
    mutated_pkg = copy.deepcopy(pkg)
    mutated_pkg["replay_spec"]["seed"] = 99
    mutated_res = StudyPipelineService.verify_replay(
        ReplayVerifyRequest(study_package=mutated_pkg)
    )
    assert mutated_res.signature_valid is True  # claimed fingerprint sig untouched
    assert mutated_res.fingerprint_matches is False

    # 3. Mutated expected_metrics
    drifted_pkg = copy.deepcopy(pkg)
    drifted_pkg["expected_metrics"]["baseline_grid_import_kwh"] += 12.5
    drifted_res = StudyPipelineService.verify_replay(
        ReplayVerifyRequest(study_package=drifted_pkg)
    )
    assert drifted_res.fingerprint_matches is True
    assert drifted_res.results_identical is False
    assert drifted_res.max_numeric_diff == pytest.approx(12.5, abs=1e-6)


def test_standalone_portfolio_scorecard_evaluation() -> None:
    req = PortfolioScorecardRequest(
        baseline={
            "electricity_markets": {
                "energy_cost_eur": 85_000.0,
                "imbalance_cost_eur": 4_500.0,
                "peak_demand_kw": 260.0,
                "grid_import_kwh": 320_000.0,
                "self_consumption_pct": 45.0,
            },
            "carbon_24_7_cfe": {
                "scope2_tco2e": 86.4,
                "total_tco2e": 86.4,
                "hourly_cfe_24_7_pct": 38.0,
            },
            "resilience_adequacy": {
                "islanded_autonomy_hours": 0.0,
                "en50160_compliance_pct": 99.0,
            },
            "finance": {
                "capex_eur": 0.0,
                "opex_eur_per_yr": 0.0,
                "salvage_value_eur": 0.0,
            },
        },
        scenarios=[
            PortfolioScorecardScenarioInput(
                scenario_id="bess_self_consumption",
                pillars={
                    "electricity_markets": {
                        "energy_cost_eur": 62_000.0,
                        "faas_ancillary_revenue_eur": 3_000.0,
                        "imbalance_cost_eur": 1_800.0,
                        "peak_demand_kw": 195.0,
                        "grid_import_kwh": 240_000.0,
                        "self_consumption_pct": 74.0,
                    },
                    "carbon_24_7_cfe": {
                        "scope2_tco2e": 64.8,
                        "total_tco2e": 64.8,
                        "hourly_cfe_24_7_pct": 66.0,
                    },
                    "resilience_adequacy": {
                        "islanded_autonomy_hours": 4.2,
                        "en50160_compliance_pct": 99.8,
                    },
                    "finance": {
                        "capex_eur": 120_000.0,
                        "opex_eur_per_yr": 1_800.0,
                        "salvage_value_eur": 14_400.0,
                    },
                },
            ),
            PortfolioScorecardScenarioInput(
                scenario_id="bess_faas_stack",
                pillars={
                    "electricity_markets": {
                        "energy_cost_eur": 66_000.0,
                        "faas_ancillary_revenue_eur": 14_500.0,
                        "imbalance_cost_eur": 1_100.0,
                        "peak_demand_kw": 205.0,
                        "grid_import_kwh": 255_000.0,
                        "self_consumption_pct": 68.0,
                    },
                    "carbon_24_7_cfe": {
                        "scope2_tco2e": 68.8,
                        "total_tco2e": 68.8,
                        "hourly_cfe_24_7_pct": 62.0,
                    },
                    "resilience_adequacy": {
                        "islanded_autonomy_hours": 3.5,
                        "en50160_compliance_pct": 99.8,
                    },
                    "finance": {
                        "capex_eur": 125_000.0,
                        "opex_eur_per_yr": 1_900.0,
                        "salvage_value_eur": 15_000.0,
                    },
                },
            ),
        ],
    )
    out = StudyPipelineService.evaluate_scorecard(req)
    assert out.scenario_count == 2
    assert set(out.scenario_ids) == {"bess_self_consumption", "bess_faas_stack"}
    assert out.portfolio_summary["best_topsis_scenario_id"] in out.scenario_ids
    assert len(out.portfolio_summary["pareto_frontier"]) >= 1


def test_request_schemas_reject_non_finite_floats() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        StudyPipelineRunRequest(discount_rate=float("nan"))
    with pytest.raises(ValidationError):
        StudyPipelineRunRequest(grid_import_limit_kw=float("inf"))
