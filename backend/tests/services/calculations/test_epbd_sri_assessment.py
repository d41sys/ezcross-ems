"""Comprehensive tests for EU EPBD 2024/1275 & SRI assessment engine."""

from __future__ import annotations

import ast
import copy
import inspect
import itertools
import math
import random
from typing import Any

import pytest

from app.services.calculations import epbd_sri_assessment as mod
from app.services.calculations.epbd_sri_assessment import (
    BUILDING_TYPES,
    CLIMATE_ZONES,
    SRI_DOMAINS,
    SRI_IMPACT_CRITERIA,
    SRI_PILLAR_CRITERIA_WEIGHTS,
    SRI_PILLARS,
    SriMethod,
    calculate_epbd_sri_assessment,
    calculate_sri_score,
    classify_sri_score,
    evaluate_epbd_compliance,
    get_sri_service_catalogue,
    get_sri_weight_profile,
    optimize_sri_retrofits,
)

# ---------------------------------------------------------------------------
# 1. Purity, Catalogue & Weight Preset Invariants
# ---------------------------------------------------------------------------


def test_module_purity_stdlib_only_and_zero_bare_sum() -> None:
    """Verify stdlib-only imports and exclusive use of math.fsum (no bare sum)."""
    source = inspect.getsource(mod)
    tree = ast.parse(source)

    allowed_imports = {
        "__future__",
        "math",
        "dataclasses",
        "collections.abc",
        "types",
        "typing",
    }
    found_imports: set[str] = set()
    bare_sum_lines: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found_imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            found_imports.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_lines.append(node.lineno)

    assert found_imports <= allowed_imports, f"Disallowed imports: {found_imports}"
    assert bare_sum_lines == [], f"Found bare sum() calls on lines: {bare_sum_lines}"


def test_service_catalogue_structure_and_level_monotonicity() -> None:
    """Method A (27) and Method B (54) cover all 9 domains with monotonic levels."""
    cat_a = get_sri_service_catalogue("A")
    cat_b = get_sri_service_catalogue("B")

    assert cat_a["method"] == "A"
    assert cat_b["method"] == "B"
    assert cat_a["service_count"] == 27
    assert cat_b["service_count"] == 54
    assert set(cat_a["services"].keys()) <= set(cat_b["services"].keys())

    for cat in (cat_a, cat_b):
        domains_present = {svc["domain"] for svc in cat["services"].values()}
        assert domains_present == set(SRI_DOMAINS)

        for sid, svc in cat["services"].items():
            scores = svc["level_scores"]
            assert len(scores) == svc["max_level"] + 1
            assert svc["max_level"] >= 1
            # Level 0 must be identically zero on all 7 impact criteria
            for crit in SRI_IMPACT_CRITERIA:
                assert scores[0][crit] == 0, f"{sid} level 0 non-zero on {crit}"
            # Non-decreasing across levels, with >=1 strict improvement per step
            for lvl in range(svc["max_level"]):
                improved = False
                for crit in SRI_IMPACT_CRITERIA:
                    cur_v = scores[lvl][crit]
                    nxt_v = scores[lvl + 1][crit]
                    assert nxt_v >= cur_v, f"{sid} decreased on {crit} at level {lvl}"
                    if nxt_v > cur_v:
                        improved = True
                assert improved, f"{sid} level {lvl}->{lvl + 1} adds zero impact"


def test_all_weight_presets_sum_to_one_and_reflect_climate_physics() -> None:
    """Every (climate_zone, building_type) preset and pillar weight sums to 1.0."""
    assert len(SRI_PILLARS) == 3
    for pillar in SRI_PILLARS:
        assert math.fsum(SRI_PILLAR_CRITERIA_WEIGHTS[pillar].values()) == pytest.approx(
            1.0, abs=1e-12
        )
    for zone in CLIMATE_ZONES:
        for bt in BUILDING_TYPES:
            profile = get_sri_weight_profile(
                country="NL", building_type=bt, climate_zone=zone
            )
            assert profile["climate_zone"] == zone
            assert profile["building_type"] == bt
            for crit in SRI_IMPACT_CRITERIA:
                dom_weights = profile["domain_weights"][crit]
                assert set(dom_weights.keys()) == set(SRI_DOMAINS)
                for w in dom_weights.values():
                    assert w >= 0.0
                assert math.fsum(dom_weights.values()) == pytest.approx(1.0, abs=1e-12)

    nl_res = get_sri_weight_profile("NL", "residential")
    be_res = get_sri_weight_profile("BE", "residential")
    se_res = get_sri_weight_profile("SE", "residential")
    es_res = get_sri_weight_profile("ES", "residential")

    assert nl_res["climate_zone"] == "western_europe"
    assert be_res["climate_zone"] == "western_europe"
    assert se_res["climate_zone"] == "northern_europe"
    assert es_res["climate_zone"] == "southern_europe"

    # Northern Europe prioritizes heating over cooling compared to Western & Southern
    se_heat = se_res["domain_weights"]["energy_efficiency"]["heating"]
    nl_heat = nl_res["domain_weights"]["energy_efficiency"]["heating"]
    es_heat = es_res["domain_weights"]["energy_efficiency"]["heating"]
    assert se_heat > nl_heat > es_heat

    se_cool = se_res["domain_weights"]["energy_efficiency"]["cooling"]
    nl_cool = nl_res["domain_weights"]["energy_efficiency"]["cooling"]
    es_cool = es_res["domain_weights"]["energy_efficiency"]["cooling"]
    assert es_cool > nl_cool > se_cool


# ---------------------------------------------------------------------------
# 2. EU 2020/2155 SRI Exact Scoring, Triage & Boundaries
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["A", "B"])
@pytest.mark.parametrize("country", ["NL", "BE", "SE", "DE", "ES", "PL"])
@pytest.mark.parametrize("building_type", ["residential", "non_residential"])
def test_sri_all_zero_and_all_max_exact_boundaries(
    method: SriMethod,
    country: str,
    building_type: str,
) -> None:
    """All level 0 -> exact 0.0% (G); all max level -> exact 100.0% (A)."""
    cat = get_sri_service_catalogue(method)

    zero_res = calculate_sri_score(
        {"method": method, "country": country, "building_type": building_type}
    )
    assert zero_res["sri_pct"] == 0.0
    assert zero_res["sri_class"] == "G"
    for p in SRI_PILLARS:
        assert zero_res["pillar_scores_pct"][p] == 0.0
    for c in SRI_IMPACT_CRITERIA:
        assert zero_res["impact_scores_pct"][c] == 0.0
    for d in SRI_DOMAINS:
        assert zero_res["domain_scores_pct"][d] == 0.0

    max_states = {sid: svc["max_level"] for sid, svc in cat["services"].items()}
    max_res = calculate_sri_score(
        {
            "method": method,
            "country": country,
            "building_type": building_type,
            "service_states": max_states,
        }
    )
    assert max_res["sri_pct"] == 100.0
    assert max_res["sri_class"] == "A"
    for p in SRI_PILLARS:
        assert max_res["pillar_scores_pct"][p] == 100.0
    for c in SRI_IMPACT_CRITERIA:
        assert max_res["impact_scores_pct"][c] == 100.0
    for d in SRI_DOMAINS:
        assert max_res["domain_scores_pct"][d] == 100.0


def test_sri_class_boundaries() -> None:
    """Check official EU SRI A-G class cutoffs."""
    assert classify_sri_score(100.0) == "A"
    assert classify_sri_score(90.0) == "A"
    assert classify_sri_score(89.999) == "B"
    assert classify_sri_score(80.0) == "B"
    assert classify_sri_score(79.999) == "C"
    assert classify_sri_score(65.0) == "C"
    assert classify_sri_score(64.999) == "D"
    assert classify_sri_score(50.0) == "D"
    assert classify_sri_score(49.999) == "E"
    assert classify_sri_score(35.0) == "E"
    assert classify_sri_score(34.999) == "F"
    assert classify_sri_score(20.0) == "F"
    assert classify_sri_score(19.999) == "G"
    assert classify_sri_score(0.0) == "G"


def test_sri_exact_triage_and_pillar_weighting_algebra() -> None:
    """Independently verify EU 2020/2155 domain/impact/pillar/overall math."""
    cat = get_sri_service_catalogue("A")
    profile = get_sri_weight_profile("NL", "non_residential")

    states: dict[str, Any] = {
        "H-1a": 3,
        "H-1d": 2,
        "H-2a": 2,
        "H-4": 3,
        "DHW-1a": 2,
        "DHW-3": 1,
        "V-1a": 3,
        "V-3": 2,
        "V-6": 3,
        "L-1a": 2,
        "L-2": 3,
        "DE-1": 2,
        "DE-2": {"level": 0, "applicable": False},
        "E-2": 3,
        "E-3": 2,
        "E-4": 2,
        "MC-4": 2,
        "MC-13": 2,
        "MC-25": 2,
        "MC-30": 1,
    }
    res = calculate_sri_score(
        {
            "method": "A",
            "country": "NL",
            "building_type": "non_residential",
            "service_states": states,
            "excluded_domains": ["cooling", "ev_charging"],
        }
    )

    assert set(res["excluded_domains"]) == {"cooling", "ev_charging"}
    assert res["domain_scores_pct"]["cooling"] is None
    assert res["domain_scores_pct"]["ev_charging"] is None
    assert res["services"]["DE-2"]["applicable"] is False

    # Independent manual calculation using math.fsum
    manual_impacts: dict[str, float] = {}
    for crit in SRI_IMPACT_CRITERIA:
        raw_w = profile["domain_weights"][crit]
        active_w: dict[str, float] = {}
        domain_ratio: dict[str, float] = {}
        for dom in SRI_DOMAINS:
            if dom in ("cooling", "ev_charging"):
                continue
            act = math.fsum(
                float(svc["level_scores"][res["services"][sid]["level"]][crit])
                for sid, svc in cat["services"].items()
                if svc["domain"] == dom and res["services"][sid]["applicable"]
            )
            mx = math.fsum(
                float(svc["level_scores"][svc["max_level"]][crit])
                for sid, svc in cat["services"].items()
                if svc["domain"] == dom and res["services"][sid]["applicable"]
            )
            if mx > 0.0 and raw_w[dom] > 0.0:
                active_w[dom] = raw_w[dom]
                domain_ratio[dom] = act / mx
        tot_w = math.fsum(active_w.values())
        # Verify normalized weights reported by engine
        for dom in SRI_DOMAINS:
            expected_nw = active_w[dom] / tot_w if dom in active_w else 0.0
            assert res["normalized_weights"][crit][dom] == pytest.approx(
                expected_nw, abs=1e-12
            )
        assert math.fsum(res["normalized_weights"][crit].values()) == pytest.approx(
            1.0, abs=1e-12
        )
        manual_impacts[crit] = (
            math.fsum(active_w[d] * domain_ratio[d] for d in active_w) / tot_w
        ) * 100.0
        assert res["impact_scores_pct"][crit] == pytest.approx(
            manual_impacts[crit], abs=1e-12
        )

    p1 = math.fsum(
        (
            0.5 * manual_impacts["energy_efficiency"],
            0.5 * manual_impacts["maintenance_fault_prediction"],
        )
    )
    p2 = math.fsum(
        (
            0.25 * manual_impacts["comfort"],
            0.25 * manual_impacts["convenience"],
            0.25 * manual_impacts["health_wellbeing"],
            0.25 * manual_impacts["information_to_occupants"],
        )
    )
    p3 = manual_impacts["energy_flexibility_storage"]
    expected_sri = math.fsum((p1, p2, p3)) / 3.0

    assert res["pillar_scores_pct"]["energy_performance_operation"] == pytest.approx(
        p1, abs=1e-12
    )
    assert res["pillar_scores_pct"]["response_to_occupant_needs"] == pytest.approx(
        p2, abs=1e-12
    )
    assert res["pillar_scores_pct"]["energy_flexibility"] == pytest.approx(
        p3, abs=1e-12
    )
    assert res["sri_pct"] == pytest.approx(expected_sri, abs=1e-12)
    assert res["sri_class"] == classify_sri_score(expected_sri)


def test_sri_zero_division_safety_when_entire_pillar_non_applicable() -> None:
    """Lighting-only building has zero energy_flexibility max score; pillars renormalize."""
    non_lighting = [d for d in SRI_DOMAINS if d != "lighting"]
    res_max = calculate_sri_score(
        {
            "method": "A",
            "country": "NL",
            "excluded_domains": non_lighting,
            "service_states": {"L-1a": 3, "L-2": 4},
        }
    )
    assert res_max["impact_scores_pct"]["energy_flexibility_storage"] is None
    assert res_max["pillar_scores_pct"]["energy_flexibility"] is None
    assert res_max["pillar_scores_pct"]["energy_performance_operation"] == 100.0
    assert res_max["pillar_scores_pct"]["response_to_occupant_needs"] == 100.0
    assert res_max["sri_pct"] == 100.0
    assert res_max["sri_class"] == "A"

    res_zero = calculate_sri_score(
        {
            "method": "A",
            "country": "NL",
            "excluded_domains": non_lighting,
        }
    )
    assert res_zero["sri_pct"] == 0.0
    assert res_zero["sri_class"] == "G"


def test_sri_custom_domain_weights_and_zero_weight_domain_fallback() -> None:
    """Custom weights override preset weights and handle zero-weighted active domains."""
    custom_weights = {
        crit: {"heating": 2.0, "monitoring_control": 2.0}
        for crit in SRI_IMPACT_CRITERIA
    }
    res = calculate_sri_score(
        {
            "method": "A",
            "country": "NL",
            "custom_domain_weights": custom_weights,
            "service_states": {
                "H-1a": 4,
                "H-1d": 4,
                "H-2a": 3,
                "H-4": 4,
                "MC-4": 2,
                "MC-13": 3,
                "MC-25": 3,
                "MC-30": 2,
                "L-1a": 3,
            },
        }
    )
    # Only heating & monitoring_control have positive weight, both at max -> 100%
    assert res["sri_pct"] == 100.0
    assert res["normalized_weights"]["energy_efficiency"]["heating"] == pytest.approx(
        0.5, abs=1e-12
    )
    assert res["normalized_weights"]["energy_efficiency"][
        "monitoring_control"
    ] == pytest.approx(0.5, abs=1e-12)
    # Lighting has applicable services but 0 weight across all criteria -> fallback score
    assert res["domain_scores_pct"]["lighting"] is not None
    assert 0.0 < res["domain_scores_pct"]["lighting"] < 100.0


# ---------------------------------------------------------------------------
# 3. EPBD (EU) 2024/1275 Compliance Gates (Art. 10, 11, 13, 14)
# ---------------------------------------------------------------------------


def test_epbd_bacs_thresholds_and_deadlines() -> None:
    """Verify Art. 13 BACS thresholds (>290 kW now, >70 kW by 2029, <=70 kW exempt)."""
    # >290 kW without BACS in 2026 -> non-compliant & SRI mandatory
    r_high_fail = evaluate_epbd_compliance(
        {
            "country": "NL",
            "building_category": "existing_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 3000.0,
            "hvac_rated_output_kw": 350.0,
            "has_bacs": False,
            "has_automatic_hydronic_balancing": False,
        }
    )
    assert r_high_fail["bacs"]["status"] == "non_compliant"
    assert r_high_fail["bacs"]["obligation_active"] is True
    assert r_high_fail["bacs"]["deadline_year"] == 2025
    assert r_high_fail["bacs"]["applicable_threshold_kw"] == 290.0
    assert r_high_fail["bacs"]["sri_assessment_mandatory"] is True
    assert r_high_fail["overall_compliant"] is False

    # >290 kW with BACS + balancing -> compliant
    r_high_ok = evaluate_epbd_compliance(
        {
            "country": "NL",
            "building_category": "existing_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 3000.0,
            "hvac_rated_output_kw": 350.0,
            "has_bacs": True,
            "has_automatic_hydronic_balancing": True,
        }
    )
    assert r_high_ok["bacs"]["status"] == "compliant"
    assert r_high_ok["bacs"]["compliant_now"] is True
    assert r_high_ok["overall_compliant"] is True

    # Exact 290.0 kW falls into >70 kW 2029 tier (strict '>' check!)
    r_mid_2026 = evaluate_epbd_compliance(
        {
            "building_category": "existing_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 1500.0,
            "hvac_rated_output_kw": 290.0,
            "has_bacs": True,
            "has_automatic_hydronic_balancing": False,
        }
    )
    assert r_mid_2026["bacs"]["status"] == "upcoming"
    assert r_mid_2026["bacs"]["deadline_year"] == 2029
    assert r_mid_2026["bacs"]["applicable_threshold_kw"] == 70.0
    assert r_mid_2026["bacs"]["sri_assessment_mandatory"] is False
    assert r_mid_2026["bacs"]["compliant_now"] is True
    assert r_mid_2026["bacs"]["compliant_at_deadline"] is False

    # Same 120 kW building in 2029 -> non_compliant
    r_mid_2029 = evaluate_epbd_compliance(
        {
            "building_category": "existing_non_residential",
            "assessment_year": 2029,
            "useful_floor_area_m2": 1500.0,
            "hvac_rated_output_kw": 120.0,
            "has_bacs": False,
            "has_automatic_hydronic_balancing": False,
        }
    )
    assert r_mid_2029["bacs"]["status"] == "non_compliant"
    assert r_mid_2029["overall_compliant"] is False

    # 70.0 kW non-res & residential -> exempt
    r_low = evaluate_epbd_compliance(
        {
            "building_category": "existing_non_residential",
            "assessment_year": 2030,
            "useful_floor_area_m2": 500.0,
            "hvac_rated_output_kw": 70.0,
        }
    )
    assert r_low["bacs"]["status"] == "exempt"

    r_res = evaluate_epbd_compliance(
        {
            "building_category": "new_residential",
            "assessment_year": 2030,
            "useful_floor_area_m2": 400.0,
            "hvac_rated_output_kw": 350.0,
        }
    )
    assert r_res["bacs"]["status"] == "exempt"


def test_epbd_solar_thresholds_and_staged_deadlines() -> None:
    """Verify Art. 10 solar-ready and staged PV deployment thresholds."""
    # New public non-res > 250 m2 in 2026 -> non-compliant without PV
    r_new_pub = evaluate_epbd_compliance(
        {
            "building_category": "new_public_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 300.0,
            "is_solar_ready": True,
            "has_solar_installation": False,
        }
    )
    assert r_new_pub["solar"]["status"] == "non_compliant"
    assert r_new_pub["solar"]["deadline_year"] == 2026
    assert r_new_pub["solar"]["applicable_area_threshold_m2"] == 250.0

    # Installed solar kWp > 0 satisfies both solar-ready and installation
    r_new_pub_pv = evaluate_epbd_compliance(
        {
            "building_category": "new_public_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 300.0,
            "installed_solar_kwp": 25.0,
        }
    )
    assert r_new_pub_pv["solar"]["status"] == "compliant"
    assert r_new_pub_pv["solar"]["is_solar_ready"] is True
    assert r_new_pub_pv["solar"]["has_solar_installation"] is True

    # Existing public staged deadlines: >2000 (2027), >750 (2028), >250 (2030), <=250 (exempt)
    for area, exp_year, exp_thresh in (
        (2500.0, 2027, 2000.0),
        (1000.0, 2028, 750.0),
        (400.0, 2030, 250.0),
    ):
        res_before = evaluate_epbd_compliance(
            {
                "building_category": "existing_public_non_residential",
                "assessment_year": exp_year - 1,
                "useful_floor_area_m2": area,
            }
        )
        assert res_before["solar"]["status"] == "upcoming"
        assert res_before["solar"]["deadline_year"] == exp_year
        assert res_before["solar"]["applicable_area_threshold_m2"] == exp_thresh

        res_at = evaluate_epbd_compliance(
            {
                "building_category": "existing_public_non_residential",
                "assessment_year": exp_year,
                "useful_floor_area_m2": area,
            }
        )
        assert res_at["solar"]["status"] == "non_compliant"

    res_pub_small = evaluate_epbd_compliance(
        {
            "building_category": "existing_public_non_residential",
            "assessment_year": 2030,
            "useful_floor_area_m2": 250.0,
        }
    )
    assert res_pub_small["solar"]["status"] == "exempt"

    # Major renovation non-res > 500 m2 (2027)
    r_reno = evaluate_epbd_compliance(
        {
            "building_category": "major_renovation_non_residential",
            "assessment_year": 2027,
            "useful_floor_area_m2": 600.0,
        }
    )
    assert r_reno["solar"]["status"] == "non_compliant"
    assert r_reno["solar"]["deadline_year"] == 2027

    # New residential: solar-ready in 2026, install by 2029
    r_new_res_2026 = evaluate_epbd_compliance(
        {
            "building_category": "new_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 140.0,
            "is_solar_ready": False,
            "has_solar_installation": False,
        }
    )
    assert r_new_res_2026["solar"]["status"] == "non_compliant"
    r_new_res_ready = evaluate_epbd_compliance(
        {
            "building_category": "new_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 140.0,
            "is_solar_ready": True,
            "has_solar_installation": False,
        }
    )
    assert r_new_res_ready["solar"]["status"] == "upcoming"
    assert r_new_res_ready["solar"]["deadline_year"] == 2029


def test_epbd_ev_infrastructure_rules() -> None:
    """Verify Art. 14 EV recharging point, pre-cabling, and ducting rules."""
    # New non-res office with 10 spaces -> 1 per 2 spaces = 5 points, 5 pre-cabled, 10 ducting
    r_office_fail = evaluate_epbd_compliance(
        {
            "building_category": "new_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 1000.0,
            "parking_spaces": 10,
            "ev_charging_points": 2,
            "ev_pre_cabled_spaces": 5,
            "ev_ducting_spaces": 5,
            "is_office_building": True,
        }
    )
    assert r_office_fail["ev_charging"]["status"] == "non_compliant"
    assert r_office_fail["ev_charging"]["min_charging_points_required"] == 5

    # Regression: 10-space new office with 5 chargers + 5 additional ducted spaces
    # (ev_pre_cabled_spaces=0) has 5 effective pre-cabled + 5 ducted = 10 -> compliant
    r_office_ducting_ok = evaluate_epbd_compliance(
        {
            "building_category": "new_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 1000.0,
            "parking_spaces": 10,
            "ev_charging_points": 5,
            "ev_pre_cabled_spaces": 0,
            "ev_ducting_spaces": 5,
            "is_office_building": True,
        }
    )
    assert r_office_ducting_ok["ev_charging"]["status"] == "compliant"
    assert r_office_ducting_ok["ev_charging"]["ev_pre_cabled_spaces"] == 5
    assert r_office_ducting_ok["ev_charging"]["ev_ducting_or_precabled_spaces"] == 10

    # General new non-res (non-office) with 10 spaces -> ceil(10/5)=2 points -> compliant
    r_non_office_ok = evaluate_epbd_compliance(
        {
            "building_category": "new_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 1000.0,
            "parking_spaces": 10,
            "ev_charging_points": 2,
            "ev_pre_cabled_spaces": 5,
            "ev_ducting_spaces": 5,
            "is_office_building": False,
        }
    )
    assert r_non_office_ok["ev_charging"]["status"] == "compliant"

    # Existing non-res > 20 spaces (30 spaces): deadline 2027, 3 points OR 15 ducting
    r_ex_upcoming = evaluate_epbd_compliance(
        {
            "building_category": "existing_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 1000.0,
            "parking_spaces": 30,
            "ev_charging_points": 1,
            "ev_ducting_spaces": 5,
        }
    )
    assert r_ex_upcoming["ev_charging"]["status"] == "upcoming"
    assert r_ex_upcoming["ev_charging"]["deadline_year"] == 2027

    r_ex_alt_ducting = evaluate_epbd_compliance(
        {
            "building_category": "existing_non_residential",
            "assessment_year": 2027,
            "useful_floor_area_m2": 1000.0,
            "parking_spaces": 30,
            "ev_charging_points": 1,
            "ev_ducting_spaces": 15,
        }
    )
    assert r_ex_alt_ducting["ev_charging"]["status"] == "compliant"
    assert r_ex_alt_ducting["ev_charging"]["alternative_ducting_satisfies_rule"] is True

    # New residential > 3 spaces (6 spaces): 1 point, 3 pre-cabled, 6 ducting
    r_res_ev = evaluate_epbd_compliance(
        {
            "building_category": "new_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 200.0,
            "parking_spaces": 6,
            "ev_charging_points": 1,
            "ev_pre_cabled_spaces": 3,
            "ev_ducting_spaces": 3,
        }
    )
    assert r_res_ev["ev_charging"]["status"] == "compliant"

    # Existing non-res with exactly 20 spaces -> exempt (threshold is > 20)
    r_ex_20 = evaluate_epbd_compliance(
        {
            "building_category": "existing_non_residential",
            "assessment_year": 2028,
            "useful_floor_area_m2": 1000.0,
            "parking_spaces": 20,
        }
    )
    assert r_ex_20["ev_charging"]["status"] == "exempt"


def test_epbd_zeb_thresholds_country_presets_and_overrides() -> None:
    """Verify Art. 11 ZEB zero fossil CO2 & <=0.90*NZEB primary energy gates."""
    # NL non-residential NZEB=60 -> ZEB=54.0; new_public deadline=2028
    r_nl_fail = evaluate_epbd_compliance(
        {
            "country": "NL",
            "building_category": "new_public_non_residential",
            "assessment_year": 2028,
            "useful_floor_area_m2": 1000.0,
            "has_solar_installation": True,
            "on_site_fossil_co2_kg_per_m2_yr": 4.2,
            "total_primary_energy_kwh_per_m2_yr": 61.5,
        }
    )
    assert r_nl_fail["zeb"]["status"] == "non_compliant"
    assert r_nl_fail["zeb"]["zeb_primary_energy_threshold_kwh_per_m2_yr"] == 54.0
    assert r_nl_fail["zeb"]["zero_onsite_fossil_co2"] is False
    assert r_nl_fail["zeb"]["primary_energy_within_limit"] is False
    assert r_nl_fail["zeb"]["primary_energy_excess_kwh_per_m2_yr"] == pytest.approx(
        7.5, abs=1e-9
    )
    assert len(r_nl_fail["remediation_actions"]) >= 2

    # SE residential NZEB=75 -> ZEB=67.5; new_residential deadline=2030
    r_se_ok = evaluate_epbd_compliance(
        {
            "country": "SE",
            "building_category": "new_residential",
            "assessment_year": 2030,
            "useful_floor_area_m2": 160.0,
            "has_solar_installation": True,
            "on_site_fossil_co2_kg_per_m2_yr": 0.0,
            "total_primary_energy_kwh_per_m2_yr": 67.5,
        }
    )
    assert r_se_ok["zeb"]["status"] == "compliant"
    assert r_se_ok["zeb"]["zeb_primary_energy_threshold_kwh_per_m2_yr"] == 67.5
    assert r_se_ok["overall_compliant"] is True
    assert r_se_ok["all_deadlines_met"] is True

    # Custom NZEB and direct ZEB overrides
    r_custom_nzeb = evaluate_epbd_compliance(
        {
            "country": "BE",
            "building_category": "new_non_residential",
            "assessment_year": 2030,
            "useful_floor_area_m2": 500.0,
            "has_solar_installation": True,
            "nzeb_primary_energy_threshold_kwh_per_m2_yr": 80.0,
            "total_primary_energy_kwh_per_m2_yr": 72.0,
        }
    )
    assert r_custom_nzeb["zeb"]["zeb_primary_energy_threshold_kwh_per_m2_yr"] == 72.0
    assert r_custom_nzeb["zeb"]["is_zeb_compliant"] is True

    r_custom_zeb = evaluate_epbd_compliance(
        {
            "country": "BE",
            "building_category": "new_non_residential",
            "assessment_year": 2030,
            "useful_floor_area_m2": 500.0,
            "has_solar_installation": True,
            "zeb_primary_energy_threshold_kwh_per_m2_yr": 50.0,
            "total_primary_energy_kwh_per_m2_yr": 55.0,
        }
    )
    assert r_custom_zeb["zeb"]["zeb_primary_energy_threshold_kwh_per_m2_yr"] == 50.0
    assert r_custom_zeb["zeb"]["is_zeb_compliant"] is False


# ---------------------------------------------------------------------------
# 4. Retrofit Optimization & Exact 0-1 Knapsack vs Brute-Force 2^N
# ---------------------------------------------------------------------------


def _brute_force_optimal_subset(
    baseline: dict[str, Any],
    packages: list[dict[str, Any]],
    budget_eur: float,
) -> tuple[list[str], float, float]:
    """Independent 2^N exhaustive enumeration reference oracle."""
    base_res = calculate_sri_score(baseline)
    base_sri = base_res["sri_pct"]
    best_gain = 0.0
    best_cost = 0.0
    best_ids: tuple[str, ...] = ()

    n = len(packages)
    for r in range(1, n + 1):
        for combo in itertools.combinations(packages, r):
            cost = math.fsum(float(p["capex_eur"]) for p in combo)
            if cost > budget_eur + 1e-9:
                continue
            merged_states: dict[str, Any] = dict(baseline.get("service_states", {}))
            for p in combo:
                for sid, lvl in p["service_upgrades"].items():
                    prev = merged_states.get(sid, 0)
                    prev_lvl = prev["level"] if isinstance(prev, dict) else int(prev)
                    if lvl > prev_lvl:
                        merged_states[sid] = lvl
            sub_in = dict(baseline)
            sub_in["service_states"] = merged_states
            gain = calculate_sri_score(sub_in)["sri_pct"] - base_sri
            ids_sorted = tuple(sorted(str(p["package_id"]) for p in combo))
            better = False
            if gain > best_gain + 1e-12:
                better = True
            elif abs(gain - best_gain) <= 1e-12:
                if cost < best_cost - 1e-9:
                    better = True
                elif abs(cost - best_cost) <= 1e-9:
                    if len(ids_sorted) < len(best_ids) or (
                        len(ids_sorted) == len(best_ids) and ids_sorted < best_ids
                    ):
                        better = True
            if better:
                best_gain = gain
                best_cost = cost
                best_ids = ids_sorted

    return list(best_ids), best_gain, best_cost


def test_retrofit_exact_knapsack_matches_brute_force_disjoint_and_overlapping() -> None:
    """Exact branch-and-bound matches exhaustive 2^N oracle across tricky cases."""
    baseline: dict[str, Any] = {
        "method": "A",
        "country": "NL",
        "building_type": "non_residential",
        "service_states": {"H-1a": 1, "MC-13": 1},
    }
    packages: list[dict[str, Any]] = [
        # Overlapping heating upgrades (submodular!)
        {
            "package_id": "heat_basic",
            "name": "Thermostatic Heating Upgrade",
            "service_upgrades": {"H-1a": 2, "H-1d": 2},
            "capex_eur": 3000.0,
            "annual_energy_savings_eur": 750.0,
        },
        {
            "package_id": "heat_advanced",
            "name": "Full Smart Heating + Grid Flex",
            "service_upgrades": {"H-1a": 4, "H-4": 4},
            "capex_eur": 9500.0,
            "annual_energy_savings_eur": 1900.0,
        },
        {
            "package_id": "bacs_core",
            "name": "BACS Fault Detection + Central EMS",
            "service_upgrades": {"MC-4": 2, "MC-13": 3, "MC-30": 2},
            "capex_eur": 8000.0,
            "annual_energy_savings_eur": 2100.0,
        },
        {
            "package_id": "bess_flex",
            "name": "BESS + Self-Consumption Optimizer",
            "service_upgrades": {"E-3": 4, "E-4": 3},
            "capex_eur": 12000.0,
            "annual_energy_savings_eur": 1500.0,
        },
        {
            "package_id": "ev_smart",
            "name": "Smart EV Bidirectional Chargers",
            "service_upgrades": {"EV-15": 3, "EV-16": 2, "EV-17": 2},
            "capex_eur": 7500.0,
            "annual_energy_savings_eur": 800.0,
        },
        {
            "package_id": "lighting_auto",
            "name": "Daylight + Occupancy Lighting",
            "service_upgrades": {"L-1a": 3, "L-2": 4},
            "capex_eur": 4500.0,
            "annual_energy_savings_eur": 900.0,
        },
        {
            "package_id": "vent_iaq",
            "name": "Demand-Controlled Ventilation + IAQ",
            "service_upgrades": {"V-1a": 4, "V-6": 4},
            "capex_eur": 6500.0,
            "annual_energy_savings_eur": 1100.0,
        },
        {
            "package_id": "free_software_tweak",
            "name": "Zero-Capex BMS Config",
            "service_upgrades": {"MC-25": 1},
            "capex_eur": 0.0,
            "annual_energy_savings_eur": 200.0,
        },
        {
            "package_id": "no_savings_shading",
            "name": "Automated Shading",
            "service_upgrades": {"DE-1": 4},
            "capex_eur": 5000.0,
            "annual_energy_savings_eur": 0.0,
        },
    ]

    for budget in (0.0, 5000.0, 12000.0, 18000.0, 26000.0, 40000.0):
        opt = optimize_sri_retrofits(
            {"baseline": baseline, "packages": packages, "budget_eur": budget}
        )
        assert opt["optimizer_method"] == "exact_branch_and_bound"
        portfolio = opt["optimal_portfolio"]
        assert portfolio is not None

        ref_ids, ref_gain, ref_cost = _brute_force_optimal_subset(
            baseline, packages, budget
        )
        assert sorted(portfolio["selected_package_ids"]) == ref_ids
        assert portfolio["delta_sri_pct"] == pytest.approx(ref_gain, abs=1e-9)
        assert portfolio["total_capex_eur"] == pytest.approx(ref_cost, abs=1e-9)
        assert portfolio["total_capex_eur"] <= budget + 1e-9
        assert portfolio["remaining_budget_eur"] == pytest.approx(
            budget - ref_cost, abs=1e-9
        )

    # Check zero-capex and zero-savings edge metrics (never inf/nan)
    rank_only = optimize_sri_retrofits({"baseline": baseline, "packages": packages})
    assert rank_only["optimizer_method"] == "ranking_only"
    assert rank_only["optimal_portfolio"] is None
    by_id = {p["package_id"]: p for p in rank_only["ranked_packages"]}
    assert by_id["free_software_tweak"]["sri_points_per_1000_eur"] is None
    assert by_id["free_software_tweak"]["simple_payback_years"] == 0.0
    assert by_id["no_savings_shading"]["simple_payback_years"] is None
    assert by_id["no_savings_shading"]["sri_points_per_1000_eur"] is not None


def test_retrofit_large_menu_greedy_with_best_singleton_fallback() -> None:
    """Menus >24 packages use greedy_with_best_singleton and handle singleton dominance."""
    cat_b = get_sri_service_catalogue("B")
    sids = list(cat_b["services"].keys())[:26]
    # Construct 26 packages: 25 small low-gain cheap packages + 1 high-gain package
    # that consumes the full budget so best-singleton beats or competes cleanly.
    packages: list[dict[str, Any]] = []
    for idx, sid in enumerate(sids[:25]):
        packages.append(
            {
                "package_id": f"pkg_{idx:02d}",
                "service_upgrades": {sid: 1},
                "capex_eur": 1000.0 + idx * 50.0,
                "annual_energy_savings_eur": 200.0,
            }
        )
    # 26th package upgrades 5 major services at max level for exact budget 10000
    packages.append(
        {
            "package_id": "pkg_mega",
            "service_upgrades": {
                "H-1a": 4,
                "H-4": 4,
                "E-3": 4,
                "MC-4": 2,
                "MC-30": 2,
            },
            "capex_eur": 10000.0,
            "annual_energy_savings_eur": 2500.0,
        }
    )

    opt = optimize_sri_retrofits(
        {
            "baseline": {"method": "B", "country": "NL"},
            "packages": packages,
            "budget_eur": 10000.0,
        }
    )
    assert opt["optimizer_method"] == "greedy_with_best_singleton"
    portfolio = opt["optimal_portfolio"]
    assert portfolio is not None
    assert portfolio["total_capex_eur"] <= 10000.0 + 1e-9
    assert portfolio["delta_sri_pct"] > 0.0

    # Also test singleton strictly beating greedy on a classic 26-package trap
    trap_packages: list[dict[str, Any]] = [
        {
            "package_id": "high_ratio_small",
            "service_upgrades": {"H-1d": 1},
            "capex_eur": 100.0,
            "annual_energy_savings_eur": 50.0,
        },
        {
            "package_id": "big_singleton",
            "service_upgrades": {
                "H-1a": 4,
                "H-4": 4,
                "E-3": 4,
                "EV-16": 2,
                "MC-25": 3,
                "MC-30": 2,
            },
            "capex_eur": 10000.0,
            "annual_energy_savings_eur": 2000.0,
        },
    ]
    for idx in range(24):
        trap_packages.append(
            {
                "package_id": f"expensive_filler_{idx:02d}",
                "service_upgrades": {"DHW-3": 1},
                "capex_eur": 9950.0,
                "annual_energy_savings_eur": 10.0,
            }
        )
    trap_opt = optimize_sri_retrofits(
        {
            "baseline": {"method": "A", "country": "NL"},
            "packages": trap_packages,
            "budget_eur": 10000.0,
        }
    )
    assert trap_opt["optimizer_method"] == "greedy_with_best_singleton"
    assert trap_opt["optimal_portfolio"] is not None
    assert trap_opt["optimal_portfolio"]["selected_package_ids"] == ["big_singleton"]

    # Regression: N > 24 competing zero-cost packages (ratio == math.inf) must break
    # ties by higher marginal gain instead of failing on abs(inf - inf) == nan.
    zero_cost_menu: list[dict[str, Any]] = [
        {
            "package_id": "free_a_small",
            "service_upgrades": {"H-1a": 1},
            "capex_eur": 0.0,
            "annual_energy_savings_eur": 50.0,
        },
        {
            "package_id": "free_b_large",
            "service_upgrades": {"H-1a": 4},
            "capex_eur": 0.0,
            "annual_energy_savings_eur": 100.0,
        },
    ]
    for idx in range(23):
        zero_cost_menu.append(
            {
                "package_id": f"paid_filler_{idx:02d}",
                "service_upgrades": {"DHW-3": 1},
                "capex_eur": 5000.0,
                "annual_energy_savings_eur": 100.0,
            }
        )
    zero_opt = optimize_sri_retrofits(
        {
            "baseline": {"method": "A", "country": "NL"},
            "packages": zero_cost_menu,
            "budget_eur": 0.0,
        }
    )
    assert zero_opt["optimizer_method"] == "greedy_with_best_singleton"
    assert zero_opt["optimal_portfolio"] is not None
    assert zero_opt["optimal_portfolio"]["selected_package_ids"] == ["free_b_large"]


def test_retrofit_excluded_domain_package_marked_non_applicable() -> None:
    """Package upgrading only an excluded domain has applicable=False and delta=0."""
    opt = optimize_sri_retrofits(
        {
            "baseline": {
                "method": "A",
                "country": "SE",
                "excluded_domains": ["cooling"],
            },
            "packages": [
                {
                    "package_id": "cool_only",
                    "service_upgrades": {"C-1a": 4, "C-4": 4},
                    "capex_eur": 4000.0,
                },
                {
                    "package_id": "heat_only",
                    "service_upgrades": {"H-1a": 4},
                    "capex_eur": 4000.0,
                },
            ],
            "budget_eur": 8000.0,
        }
    )
    by_id = {p["package_id"]: p for p in opt["ranked_packages"]}
    assert by_id["cool_only"]["applicable"] is False
    assert by_id["cool_only"]["delta_sri_pct"] == 0.0
    assert by_id["cool_only"]["selected"] is False
    assert by_id["heat_only"]["selected"] is True


# ---------------------------------------------------------------------------
# 5. Combined Assessment & Caller Immutability
# ---------------------------------------------------------------------------


def test_combined_assessment_with_bacs_inference_and_immutability() -> None:
    """End-to-end assessment infers BACS flags when omitted and never mutates input."""
    payload: dict[str, Any] = {
        "sri": {
            "method": "A",
            "country": "NL",
            "building_type": "non_residential",
            "service_states": {
                "H-1a": 2,
                "H-1d": 2,
                "MC-4": 2,
                "MC-13": 2,
                "MC-30": 1,
            },
        },
        "epbd_compliance": {
            "building_category": "existing_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 2500.0,
            "hvac_rated_output_kw": 320.0,
            "parking_spaces": 25,
            "ev_charging_points": 3,
            "on_site_fossil_co2_kg_per_m2_yr": 0.0,
            "total_primary_energy_kwh_per_m2_yr": 50.0,
        },
        "retrofits": {
            "packages": [
                {
                    "package_id": "bess_pkg",
                    "service_upgrades": {"E-3": 4, "E-4": 3},
                    "capex_eur": 15000.0,
                    "annual_energy_savings_eur": 2200.0,
                }
            ],
            "budget_eur": 20000.0,
        },
    }
    snapshot = copy.deepcopy(payload)
    result = calculate_epbd_sri_assessment(payload)
    assert payload == snapshot

    assert result["epbd_compliance"] is not None
    # Inferred from H-1a>=2, H-1d>=2, MC-4>=2, MC-13>=2, MC-30>=1 -> BACS compliant!
    assert result["epbd_compliance"]["bacs"]["has_bacs"] is True
    assert result["epbd_compliance"]["bacs"]["has_automatic_hydronic_balancing"] is True
    assert result["epbd_compliance"]["bacs"]["status"] == "compliant"
    assert result["summary"]["epbd_overall_compliant"] is True
    assert result["summary"]["recommended_retrofit_ids"] == ["bess_pkg"]
    assert result["summary"]["post_retrofit_sri_pct"] is not None
    assert result["summary"]["post_retrofit_sri_pct"] > result["summary"]["sri_pct"]

    # Minimal SRI-only assessment
    sri_only = calculate_epbd_sri_assessment({"sri": {"method": "A", "country": "BE"}})
    assert sri_only["epbd_compliance"] is None
    assert sri_only["retrofit_optimization"] is None
    assert sri_only["summary"]["epbd_overall_compliant"] is None

    # Ranking-only retrofits (no budget_eur) + upcoming ZEB (2026 < 2028)
    ranking_combo = calculate_epbd_sri_assessment(
        {
            "sri": {"method": "A", "country": "NL"},
            "epbd_compliance": {
                "building_category": "new_public_non_residential",
                "assessment_year": 2026,
                "useful_floor_area_m2": 400.0,
                "has_solar_installation": True,
                "on_site_fossil_co2_kg_per_m2_yr": 2.0,
                "total_primary_energy_kwh_per_m2_yr": 40.0,
            },
            "retrofits": {
                "packages": [
                    {
                        "package_id": "pkg_z",
                        "service_upgrades": {"H-1a": 4},
                        "capex_eur": 3000.0,
                    },
                    {
                        "package_id": "pkg_a",
                        "service_upgrades": {"H-1a": 4},
                        "capex_eur": 3000.0,
                    },
                ]
            },
        }
    )
    assert ranking_combo["epbd_compliance"] is not None
    assert ranking_combo["epbd_compliance"]["zeb"]["status"] == "upcoming"
    assert ranking_combo["epbd_compliance"]["zeb"]["compliant_now"] is True
    assert ranking_combo["epbd_compliance"]["zeb"]["compliant_at_deadline"] is False
    assert ranking_combo["summary"]["recommended_retrofit_ids"] == ["pkg_a"]


def test_retrofit_deterministic_tie_breaking_and_empty_packages() -> None:
    """Identical gain breaks ties by lower cost, then fewer packages, then lex ID."""
    empty_opt = optimize_sri_retrofits(
        {"baseline": {"method": "A"}, "packages": [], "budget_eur": 5000.0}
    )
    assert empty_opt["optimal_portfolio"] is not None
    assert empty_opt["optimal_portfolio"]["selected_package_ids"] == []
    assert empty_opt["optimal_portfolio"]["delta_sri_pct"] == 0.0

    # Identical upgrade at different capex -> cheaper wins
    cost_tie = optimize_sri_retrofits(
        {
            "baseline": {"method": "A", "country": "NL"},
            "packages": [
                {
                    "package_id": "expensive_a",
                    "service_upgrades": {"H-1a": 4},
                    "capex_eur": 4000.0,
                },
                {
                    "package_id": "cheap_b",
                    "service_upgrades": {"H-1a": 4},
                    "capex_eur": 2500.0,
                },
            ],
            "budget_eur": 10000.0,
        }
    )
    assert cost_tie["optimal_portfolio"] is not None
    assert cost_tie["optimal_portfolio"]["selected_package_ids"] == ["cheap_b"]

    # Identical upgrade & identical capex -> lex smallest package_id wins
    id_tie = optimize_sri_retrofits(
        {
            "baseline": {"method": "A", "country": "NL"},
            "packages": [
                {
                    "package_id": "pkg_zeta",
                    "service_upgrades": {"H-1a": 4},
                    "capex_eur": 2500.0,
                },
                {
                    "package_id": "pkg_alpha",
                    "service_upgrades": {"H-1a": 4},
                    "capex_eur": 2500.0,
                },
            ],
            "budget_eur": 10000.0,
        }
    )
    assert id_tie["optimal_portfolio"] is not None
    assert id_tie["optimal_portfolio"]["selected_package_ids"] == ["pkg_alpha"]


# ---------------------------------------------------------------------------
# 6. 250 Randomized Fuzz Trials: [0, 100] Bounds & Monotonicity
# ---------------------------------------------------------------------------


def test_fuzz_250_trials_bounds_renormalization_and_monotonicity() -> None:
    """250 seeded fuzz trials verifying [0, 100] bounds, weight sums, and monotonicity."""
    rng = random.Random(20241275)
    countries = ["NL", "BE", "SE", "DE", "FR", "ES", "IT", "PL"]
    methods: tuple[SriMethod, ...] = ("A", "B")
    cats = {m: get_sri_service_catalogue(m)["services"] for m in methods}

    for _ in range(250):
        method = rng.choice(methods)
        country = rng.choice(countries)
        building_type = rng.choice(BUILDING_TYPES)
        services_meta = cats[method]

        # Randomly exclude 0..4 domains
        n_excl = rng.randint(0, 4)
        excluded = rng.sample(list(SRI_DOMAINS), k=n_excl)
        excluded_set = set(excluded)

        states: dict[str, Any] = {}
        applicable_sids: list[str] = []
        for sid, meta in services_meta.items():
            if meta["domain"] in excluded_set:
                continue
            if rng.random() < 0.12:
                states[sid] = {"applicable": False, "level": 0}
            else:
                lvl = rng.randint(0, int(meta["max_level"]))
                states[sid] = lvl
                applicable_sids.append(sid)

        if not applicable_sids:
            first_sid = next(
                sid
                for sid, m in services_meta.items()
                if m["domain"] not in excluded_set
            )
            states[first_sid] = 0
            applicable_sids.append(first_sid)

        base_input: dict[str, Any] = {
            "method": method,
            "country": country,
            "building_type": building_type,
            "excluded_domains": excluded,
            "service_states": states,
        }
        base_res = calculate_sri_score(base_input)

        # Strict [0.0, 100.0] bounds and finite outputs
        assert math.isfinite(base_res["sri_pct"])
        assert 0.0 <= base_res["sri_pct"] <= 100.0
        assert base_res["sri_class"] == classify_sri_score(base_res["sri_pct"])

        for crit in SRI_IMPACT_CRITERIA:
            score_c = base_res["impact_scores_pct"][crit]
            nw = base_res["normalized_weights"][crit]
            if score_c is not None:
                assert 0.0 <= score_c <= 100.0
                assert math.fsum(nw.values()) == pytest.approx(1.0, abs=1e-11)
            else:
                assert math.fsum(nw.values()) == 0.0

        # Upgrade 1..5 random applicable services to higher levels -> never decreases SRI
        upgraded_states = copy.deepcopy(states)
        k_up = min(len(applicable_sids), rng.randint(1, 5))
        for sid in rng.sample(applicable_sids, k=k_up):
            max_l = int(services_meta[sid]["max_level"])
            cur_l = int(upgraded_states[sid])
            if cur_l < max_l:
                upgraded_states[sid] = rng.randint(cur_l + 1, max_l)

        up_res = calculate_sri_score(
            {
                "method": method,
                "country": country,
                "building_type": building_type,
                "excluded_domains": excluded,
                "service_states": upgraded_states,
            }
        )
        assert 0.0 <= up_res["sri_pct"] <= 100.0
        assert up_res["sri_pct"] >= base_res["sri_pct"] - 1e-12


# ---------------------------------------------------------------------------
# 7. Exhaustive Input Validation Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_val", [math.nan, math.inf, -math.inf, True, False, -0.1, 100.1]
)
def test_classify_sri_score_rejects_invalid_values(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        classify_sri_score(bad_val)


def test_sri_score_validation_errors() -> None:
    """Reject bad types, NaN/Inf/bool, unknown services, out-of-range levels, conflicts."""
    with pytest.raises(ValueError):
        calculate_sri_score("not_a_dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        calculate_sri_score({"method": "C"})
    with pytest.raises(ValueError):
        calculate_sri_score({"country": "XX"})
    with pytest.raises(ValueError):
        calculate_sri_score({"climate_zone": "antarctic"})
    with pytest.raises(ValueError):
        calculate_sri_score({"building_type": "industrial"})
    with pytest.raises(ValueError):
        calculate_sri_score({"service_states": {"UNKNOWN-99": 1}})
    # Method B service under Method A rejected
    with pytest.raises(ValueError, match="Method B"):
        calculate_sri_score({"method": "A", "service_states": {"H-1b": 1}})
    # Bool, float, negative, or > max_level rejected
    for bad_lvl in (True, False, 1.5, -1, 99, math.nan):
        with pytest.raises(ValueError):
            calculate_sri_score({"service_states": {"H-1a": bad_lvl}})
    # Bad service state dict
    with pytest.raises(ValueError):
        calculate_sri_score({"service_states": {"H-1a": {"extra": 1, "level": 1}}})
    with pytest.raises(ValueError):
        calculate_sri_score(
            {"service_states": {"H-1a": {"applicable": "yes", "level": 1}}}
        )
    with pytest.raises(ValueError):
        calculate_sri_score({"service_states": {"H-1a": {"applicable": True}}})
    # Conflict between excluded_domains and applicable service
    with pytest.raises(ValueError):
        calculate_sri_score(
            {"excluded_domains": ["cooling"], "service_states": {"C-1a": 2}}
        )
    with pytest.raises(ValueError):
        calculate_sri_score(
            {
                "excluded_domains": ["cooling"],
                "service_states": {"C-1a": {"applicable": True, "level": 2}},
            }
        )
    # Invalid excluded_domains type or name
    with pytest.raises(ValueError):
        calculate_sri_score({"excluded_domains": "cooling"})
    with pytest.raises(ValueError):
        calculate_sri_score({"excluded_domains": ["telepathy"]})
    # All domains excluded -> zero applicable services
    with pytest.raises(ValueError):
        calculate_sri_score({"excluded_domains": list(SRI_DOMAINS)})
    # Invalid custom weights
    with pytest.raises(ValueError):
        calculate_sri_score({"custom_domain_weights": {"bad_crit": {"heating": 1.0}}})
    with pytest.raises(ValueError):
        calculate_sri_score(
            {"custom_domain_weights": {"energy_efficiency": {"bad_dom": 1.0}}}
        )
    with pytest.raises(ValueError):
        calculate_sri_score(
            {"custom_domain_weights": {"energy_efficiency": {"heating": -0.5}}}
        )
    with pytest.raises(ValueError):
        calculate_sri_score(
            {"custom_domain_weights": {"energy_efficiency": {"heating": math.nan}}}
        )
    with pytest.raises(ValueError):
        calculate_sri_score(
            {"custom_domain_weights": {"energy_efficiency": {"heating": True}}}
        )
    with pytest.raises(ValueError):
        calculate_sri_score(
            {"custom_domain_weights": {"energy_efficiency": {"heating": 0.0}}}
        )


def test_epbd_compliance_validation_errors() -> None:
    """Reject NaN/Inf/bool/negative values and invalid categories in EPBD checks."""
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"building_category": "spaceship"})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"useful_floor_area_m2": 0.0})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"useful_floor_area_m2": math.nan})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"hvac_rated_output_kw": -1.0})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"hvac_rated_output_kw": math.inf})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"hvac_rated_output_kw": True})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"parking_spaces": True})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"parking_spaces": -5})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"assessment_year": 1999})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"has_bacs": 1})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"on_site_fossil_co2_kg_per_m2_yr": -0.1})
    with pytest.raises(ValueError):
        evaluate_epbd_compliance({"zeb_primary_energy_threshold_kwh_per_m2_yr": 0.0})


def test_retrofit_and_combined_validation_errors() -> None:
    """Reject duplicate IDs, negative capex, NaN budget, empty upgrades, missing sri."""
    with pytest.raises(ValueError):
        optimize_sri_retrofits({"baseline": {}, "packages": "not_a_list"})
    with pytest.raises(ValueError):
        optimize_sri_retrofits({"baseline": {}, "packages": [], "budget_eur": -100.0})
    with pytest.raises(ValueError):
        optimize_sri_retrofits({"baseline": {}, "packages": [], "budget_eur": math.nan})
    with pytest.raises(ValueError):
        optimize_sri_retrofits(
            {
                "baseline": {},
                "packages": [
                    {
                        "package_id": "dup",
                        "service_upgrades": {"H-1a": 2},
                        "capex_eur": 1000.0,
                    },
                    {
                        "package_id": "dup",
                        "service_upgrades": {"H-1d": 2},
                        "capex_eur": 1000.0,
                    },
                ],
            }
        )
    with pytest.raises(ValueError):
        optimize_sri_retrofits(
            {
                "baseline": {},
                "packages": [
                    {
                        "package_id": "empty_up",
                        "service_upgrades": {},
                        "capex_eur": 1000.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError):
        optimize_sri_retrofits(
            {
                "baseline": {"method": "A"},
                "packages": [
                    {
                        "package_id": "method_b_only",
                        "service_upgrades": {"H-1b": 2},
                        "capex_eur": 1000.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError):
        optimize_sri_retrofits(
            {
                "baseline": {},
                "packages": [
                    {
                        "package_id": "bad_sid",
                        "service_upgrades": {"NOPE": 1},
                        "capex_eur": 1000.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError):
        calculate_epbd_sri_assessment({})
