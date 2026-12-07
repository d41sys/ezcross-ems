"""Comprehensive hardening tests for batch-1 Pydantic v2 schemas (Issue #361).

Covers all 11 hardened schema modules:
- costs, demand_profile, demo_site, flexibility, market, regulation,
  revenue, sizing, compliance, explanation, explanation_artifact.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.models.enums import AssetType
from app.schemas.compliance import (
    AlgorithmSummary,
    ComplianceCheck,
    ComplianceChecklist,
    ComplianceChecklistResponse,
    ComplianceMetadata,
    ComplianceReportResponse,
    ExtractedRule,
    ExtractedRulesSummary,
    OverrideEntry,
    OverrideHistory,
    ShapFeature,
    ShapSummary,
)
from app.schemas.costs import AssetCostItem, CostCalculateRequest, ProjectCostSummary
from app.schemas.demand_profile import DemandProfileResponse
from app.schemas.demo_site import DemoSiteResponse
from app.schemas.explanation import (
    AIDecisionOverrideRequest,
    AIDecisionResponse,
    AlgorithmRecommendationResponse,
    CounterfactualRequest,
    CounterfactualResponse,
    FeatureImportanceSummary,
    HourlyExplanationResponse,
    ScenarioRecommendationRequest,
    ScenarioRecommendationResponse,
    ShapExplanationRequest,
    ShapExplanationResponse,
    ShapSummaryResponse,
)
from app.schemas.explanation_artifact import (
    ArtifactCreate,
    ArtifactResponse,
    BlockResponse,
    CounterfactualProposalCreate,
    CounterfactualProposalResponse,
    CounterfactualRunRequest,
    CounterfactualRunResponse,
    EvidenceBlock,
    QualityMetric,
    SelectionRequest,
)
from app.schemas.flexibility import FlexHour, FlexibilityResponse
from app.schemas.market import EligibilityResponse, MarketServiceResponse, PriceRange
from app.schemas.regulation import RegulationSearchRequest, RegulationSearchResponse
from app.schemas.revenue import (
    MonthlyBreakdownItem,
    MonthlyRevenue,
    RevenueProjectionResponse,
)
from app.schemas.sizing import SizingRecommendation, SizingResponse

NON_FINITE_FLOATS = [math.nan, math.inf, -math.inf]
NOW = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


def _deep_nested_dict(depth: int, leaf: Any) -> dict[str, Any]:
    """Build a deeply nested dict iteratively (safe above sys.getrecursionlimit)."""
    node: Any = leaf
    for idx in range(depth):
        node = {f"level_{idx}": [node]}
    assert isinstance(node, dict)
    return node


# ── 1. costs.py ──────────────────────────────────────────────────────────────


class TestCostsSchemas:
    def test_valid_asset_cost_and_summary(self) -> None:
        item = AssetCostItem(
            asset_id=1,
            asset_name="Rooftop PV",
            asset_type="SOLAR_PV",
            capacity_kw=50.0,
            capex_eur=45_000.0,
            annual_opex_eur=600.0,
            lcoe_eur_per_kwh=0.06,
        )
        summary = ProjectCostSummary(
            total_capex_eur=45_000.0,
            total_annual_opex_eur=600.0,
            npv_eur=-12_500.0,  # Negative NPV is physically valid
            simple_payback_years=7.5,
            items=[item],
        )
        assert summary.npv_eur == -12_500.0
        assert CostCalculateRequest().discount_rate == 0.05

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    @pytest.mark.parametrize(
        "field", ["capacity_kw", "capex_eur", "annual_opex_eur", "lcoe_eur_per_kwh"]
    )
    def test_asset_cost_rejects_non_finite(self, bad: float, field: str) -> None:
        kwargs: dict[str, Any] = {
            "asset_id": 1,
            "asset_name": "PV",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 10.0,
            "capex_eur": 1000.0,
            "annual_opex_eur": 50.0,
            "lcoe_eur_per_kwh": 0.05,
        }
        kwargs[field] = bad
        with pytest.raises(ValidationError):
            AssetCostItem(**kwargs)

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    @pytest.mark.parametrize(
        "field",
        [
            "total_capex_eur",
            "total_annual_opex_eur",
            "npv_eur",
            "simple_payback_years",
        ],
    )
    def test_summary_rejects_non_finite(self, bad: float, field: str) -> None:
        kwargs: dict[str, Any] = {
            "total_capex_eur": 1000.0,
            "total_annual_opex_eur": 50.0,
            "npv_eur": 200.0,
            "simple_payback_years": 5.0,
            "items": [],
        }
        kwargs[field] = bad
        with pytest.raises(ValidationError):
            ProjectCostSummary(**kwargs)

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_cost_calculate_request_rejects_non_finite(self, bad: float) -> None:
        with pytest.raises(ValidationError):
            CostCalculateRequest(discount_rate=bad)
        with pytest.raises(ValidationError):
            CostCalculateRequest(annual_revenue_eur=bad)

    def test_cost_bounds_blank_and_bool_rejections(self) -> None:
        with pytest.raises(ValidationError):
            CostCalculateRequest(discount_rate=-0.01)
        with pytest.raises(ValidationError):
            CostCalculateRequest(discount_rate=1.01)
        with pytest.raises(ValidationError):
            CostCalculateRequest(annual_revenue_eur=-1.0)
        with pytest.raises(ValidationError):
            CostCalculateRequest(discount_rate=True)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            AssetCostItem(
                asset_id=1,
                asset_name="   ",
                asset_type="SOLAR_PV",
                capacity_kw=1.0,
                capex_eur=1.0,
                annual_opex_eur=1.0,
            )
        with pytest.raises(ValidationError):
            AssetCostItem(
                asset_id=1,
                asset_name="PV",
                asset_type="SOLAR_PV",
                capacity_kw=-1.0,
                capex_eur=1.0,
                annual_opex_eur=1.0,
            )


# ── 2. demand_profile.py ─────────────────────────────────────────────────────


class TestDemandProfileSchemas:
    def test_valid_from_attributes(self) -> None:
        row = SimpleNamespace(
            id=1,
            demand_type="electricity",
            resolution="hourly",
            values=[0.0, 12.5, 18.2],
            peak_kw=18.2,
            annual_kwh=42_000.0,
            building_id=7,
        )
        resp = DemandProfileResponse.model_validate(row)
        assert resp.peak_kw == 18.2

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite_in_scalars_and_values(self, bad: float) -> None:
        base: dict[str, Any] = {
            "id": 1,
            "demand_type": "electricity",
            "resolution": "hourly",
            "values": [1.0, 2.0],
            "peak_kw": 2.0,
            "annual_kwh": 100.0,
            "building_id": 1,
        }
        with pytest.raises(ValidationError):
            DemandProfileResponse(**{**base, "values": [1.0, bad]})
        with pytest.raises(ValidationError):
            DemandProfileResponse(**{**base, "peak_kw": bad})
        with pytest.raises(ValidationError):
            DemandProfileResponse(**{**base, "annual_kwh": bad})

    def test_rejects_negative_blank_and_bool(self) -> None:
        base: dict[str, Any] = {
            "id": 1,
            "demand_type": "electricity",
            "resolution": "hourly",
            "values": [1.0],
            "peak_kw": 1.0,
            "annual_kwh": 10.0,
            "building_id": 1,
        }
        with pytest.raises(ValidationError):
            DemandProfileResponse(**{**base, "demand_type": "  "})
        with pytest.raises(ValidationError):
            DemandProfileResponse(**{**base, "peak_kw": -0.1})
        with pytest.raises(ValidationError):
            DemandProfileResponse(**{**base, "annual_kwh": -0.1})
        with pytest.raises(ValidationError):
            DemandProfileResponse(**{**base, "values": [1.0, True]})


# ── 3. demo_site.py ──────────────────────────────────────────────────────────


class TestDemoSiteSchemas:
    def test_valid_from_attributes_with_nested_payloads(self) -> None:
        row = SimpleNamespace(
            id=1,
            name="Eindhoven Campus",
            country="NL",
            city="Eindhoven",
            latitude=51.4486,
            longitude=5.4907,
            site_type="campus",
            description=None,
            assets=[{"type": "SOLAR_PV", "kw": 120.0, "active": True, "note": None}],
            kpis={"self_consumption": 0.72, "tags": ["pilot", 2026]},
        )
        resp = DemoSiteResponse.model_validate(row)
        assert resp.latitude == 51.4486

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite_coords_and_nested_payloads(self, bad: float) -> None:
        base: dict[str, Any] = {
            "id": 1,
            "name": "Site",
            "country": "NL",
            "city": "Eindhoven",
            "latitude": 51.4,
            "longitude": 5.5,
            "site_type": "campus",
            "description": None,
            "assets": None,
            "kpis": None,
        }
        with pytest.raises(ValidationError):
            DemoSiteResponse(**{**base, "latitude": bad})
        with pytest.raises(ValidationError):
            DemoSiteResponse(**{**base, "longitude": bad})
        with pytest.raises(ValidationError):
            DemoSiteResponse(**{**base, "assets": [{"nested": {"val": [bad]}}]})
        with pytest.raises(ValidationError):
            DemoSiteResponse(**{**base, "kpis": _deep_nested_dict(1500, bad)})

    def test_rejects_invalid_coords_and_blank_strings(self) -> None:
        base: dict[str, Any] = {
            "id": 1,
            "name": "Site",
            "country": "NL",
            "city": "Eindhoven",
            "latitude": 51.4,
            "longitude": 5.5,
            "site_type": "campus",
            "description": None,
            "assets": None,
            "kpis": None,
        }
        with pytest.raises(ValidationError):
            DemoSiteResponse(**{**base, "latitude": 91.0})
        with pytest.raises(ValidationError):
            DemoSiteResponse(**{**base, "longitude": -181.0})
        with pytest.raises(ValidationError):
            DemoSiteResponse(**{**base, "city": "\t\n"})
        with pytest.raises(ValidationError):
            DemoSiteResponse(**{**base, "latitude": False})


# ── 4. flexibility.py ────────────────────────────────────────────────────────


class TestFlexibilitySchemas:
    def test_valid_flexibility_response(self) -> None:
        resp = FlexibilityResponse(
            environment_id=4,
            date="2026-05-01",
            hours=[
                FlexHour(
                    hour=0,
                    flex_up_kw=12.0,
                    flex_down_kw=8.5,
                    breakdown={"battery": 12.0, "ev": None, "active": True},
                    confidence=0.95,
                )
            ],
            total_flex_up_kw=12.0,
            total_flex_down_kw=8.5,
        )
        assert resp.hours[0].confidence == 0.95

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite(self, bad: float) -> None:
        with pytest.raises(ValidationError):
            FlexHour(hour=0, flex_up_kw=bad, flex_down_kw=1.0)
        with pytest.raises(ValidationError):
            FlexHour(
                hour=0,
                flex_up_kw=1.0,
                flex_down_kw=1.0,
                breakdown={"nested": [bad]},
            )
        with pytest.raises(ValidationError):
            FlexibilityResponse(
                environment_id=1,
                date="2026-05-01",
                hours=[],
                total_flex_up_kw=bad,
                total_flex_down_kw=0.0,
            )

    def test_rejects_bounds_and_invalid_dates(self) -> None:
        with pytest.raises(ValidationError):
            FlexHour(hour=24, flex_up_kw=1.0, flex_down_kw=1.0)
        with pytest.raises(ValidationError):
            FlexHour(hour=-1, flex_up_kw=1.0, flex_down_kw=1.0)
        with pytest.raises(ValidationError):
            FlexHour(hour=0, flex_up_kw=-1.0, flex_down_kw=1.0)
        with pytest.raises(ValidationError):
            FlexHour(hour=0, flex_up_kw=1.0, flex_down_kw=1.0, confidence=1.5)
        with pytest.raises(ValidationError):
            FlexHour(hour=True, flex_up_kw=1.0, flex_down_kw=1.0)  # type: ignore[arg-type]
        for bad_date in ("", "   ", "2026-02-30", "20260501", "not-a-date"):
            with pytest.raises(ValidationError):
                FlexibilityResponse(
                    environment_id=1,
                    date=bad_date,
                    hours=[],
                    total_flex_up_kw=0.0,
                    total_flex_down_kw=0.0,
                )


# ── 5. market.py ─────────────────────────────────────────────────────────────


class TestMarketSchemas:
    def test_valid_market_schemas_including_negative_prices(self) -> None:
        pr = PriceRange(min=-50.0, max=250.0, avg=80.0)
        row = SimpleNamespace(
            id=1,
            name="aFRR Up",
            service_type="aFRR",
            country="NL",
            min_capacity_mw=1.0,
            min_duration_hours=0.25,
            price_range_eur=pr,
            risk_level="medium",
            description=None,
        )
        svc = MarketServiceResponse.model_validate(row)
        assert svc.price_range_eur is not None
        assert svc.price_range_eur.min == -50.0

        elig = EligibilityResponse(
            eligible=True,
            portfolio_capacity_mw=2.5,
            min_required_mw=1.0,
            gap_mw=-1.5,  # Signed gap allowed
            reason=None,
        )
        assert elig.eligible is True

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite(self, bad: float) -> None:
        with pytest.raises(ValidationError):
            PriceRange(min=bad, max=10.0, avg=5.0)
        with pytest.raises(ValidationError):
            EligibilityResponse(
                eligible=False,
                portfolio_capacity_mw=bad,
                min_required_mw=1.0,
                gap_mw=1.0,
                reason="shortfall",
            )

    def test_rejects_inverted_price_range_and_bounds(self) -> None:
        with pytest.raises(ValidationError):
            PriceRange(min=100.0, max=50.0, avg=75.0)
        with pytest.raises(ValidationError):
            PriceRange(min=10.0, max=50.0, avg=60.0)
        with pytest.raises(ValidationError):
            PriceRange(min=False, max=50.0, avg=20.0)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            MarketServiceResponse(
                id=1,
                name="   ",
                service_type="FCR",
                country="NL",
                min_capacity_mw=1.0,
                min_duration_hours=None,
                price_range_eur=None,
                risk_level="low",
                description=None,
            )
        with pytest.raises(ValidationError):
            MarketServiceResponse(
                id=1,
                name="FCR",
                service_type="FCR",
                country="NL",
                min_capacity_mw=-0.1,
                min_duration_hours=None,
                price_range_eur=None,
                risk_level="low",
                description=None,
            )


# ── 6. regulation.py ─────────────────────────────────────────────────────────


class TestRegulationSchemas:
    def test_valid_request_and_response_with_negative_scores(self) -> None:
        req = RegulationSearchRequest(query="data access", max_tokens=4000)
        assert req.max_tokens == 4000
        resp = RegulationSearchResponse(
            query="offtopic",
            retriever="hybrid+ce",
            articles=[{"id": "art16", "rank": 1, "score": 0.85, "meta": None}],
            estimated_tokens=42,
            answerable_score=-4.0,
            answerable_threshold=-0.74,
            answerable=False,
        )
        assert resp.answerable is False

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite_scores_and_articles(self, bad: float) -> None:
        base: dict[str, Any] = {
            "query": "grid",
            "retriever": "bm25",
            "articles": [],
            "estimated_tokens": 0,
        }
        with pytest.raises(ValidationError):
            RegulationSearchResponse(**{**base, "answerable_score": bad})
        with pytest.raises(ValidationError):
            RegulationSearchResponse(**{**base, "answerable_threshold": bad})
        with pytest.raises(ValidationError):
            RegulationSearchResponse(
                **{**base, "articles": [{"scores": {"dense": bad}}]}
            )

    def test_rejects_blank_query_negative_tokens_and_bool(self) -> None:
        with pytest.raises(ValidationError):
            RegulationSearchRequest(query="   ")
        with pytest.raises(ValidationError):
            RegulationSearchRequest(query="grid", max_tokens=True)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            RegulationSearchResponse(
                query="grid",
                retriever="bm25",
                articles=[],
                estimated_tokens=-1,
            )


# ── 7. revenue.py ────────────────────────────────────────────────────────────


class TestRevenueSchemas:
    def test_valid_revenue_projection(self) -> None:
        resp = RevenueProjectionResponse(
            environment_id=1,
            scenario_id=2,
            monthly=[
                MonthlyRevenue(
                    period="2026-01",
                    total_amount_eur=-15.5,  # Negative settlement allowed
                    total_energy_kwh=120.0,
                    breakdown=[
                        MonthlyBreakdownItem(
                            market_service_id=3,
                            market_service_name="FCR",
                            amount_eur=-15.5,
                            energy_kwh=120.0,
                        )
                    ],
                )
            ],
            total_eur=-15.5,
            total_kwh=120.0,
            cumulative_eur=[-15.5],
        )
        assert resp.monthly[0].period == "2026-01"

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite(self, bad: float) -> None:
        with pytest.raises(ValidationError):
            MonthlyBreakdownItem(
                market_service_id=1,
                market_service_name="FCR",
                amount_eur=bad,
                energy_kwh=1.0,
            )
        with pytest.raises(ValidationError):
            RevenueProjectionResponse(
                environment_id=1,
                scenario_id=1,
                monthly=[],
                total_eur=0.0,
                total_kwh=0.0,
                cumulative_eur=[0.0, bad],
            )

    def test_rejects_invalid_period_negative_energy_and_bool(self) -> None:
        for bad_period in ("", "   ", "2026-00", "2026-13", "2026-1", "2026-01-01"):
            with pytest.raises(ValidationError):
                MonthlyRevenue(
                    period=bad_period,
                    total_amount_eur=0.0,
                    total_energy_kwh=0.0,
                    breakdown=[],
                )
        with pytest.raises(ValidationError):
            MonthlyBreakdownItem(
                market_service_id=1,
                market_service_name="FCR",
                amount_eur=10.0,
                energy_kwh=-1.0,
            )
        with pytest.raises(ValidationError):
            RevenueProjectionResponse(
                environment_id=1,
                scenario_id=1,
                monthly=[],
                total_eur=0.0,
                total_kwh=0.0,
                cumulative_eur=[True],  # type: ignore[list-item]
            )


# ── 8. sizing.py ─────────────────────────────────────────────────────────────


class TestSizingSchemas:
    def test_valid_sizing_including_zero_capacity(self) -> None:
        rec = SizingRecommendation(
            asset_type=AssetType.EV_CHARGER,
            recommended_capacity_kw=0.0,
            unit="kW",
            rationale="0 × 11 kW AC points for 50 m² of floor area.",
        )
        resp = SizingResponse(environment_id=1, recommendations=[rec])
        assert resp.recommendations[0].recommended_capacity_kw == 0.0

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite(self, bad: float) -> None:
        with pytest.raises(ValidationError):
            SizingRecommendation(
                asset_type=AssetType.SOLAR_PV,
                recommended_capacity_kw=bad,
                unit="kWp",
                rationale="Sized for roof.",
            )

    def test_rejects_negative_blank_and_bool(self) -> None:
        with pytest.raises(ValidationError):
            SizingRecommendation(
                asset_type=AssetType.BATTERY,
                recommended_capacity_kw=-5.0,
                unit="kWh",
                rationale="Negative invalid.",
            )
        with pytest.raises(ValidationError):
            SizingRecommendation(
                asset_type=AssetType.BATTERY,
                recommended_capacity_kw=10.0,
                unit="   ",
                rationale="Blank unit.",
            )
        with pytest.raises(ValidationError):
            SizingRecommendation(
                asset_type=AssetType.BATTERY,
                recommended_capacity_kw=True,  # type: ignore[arg-type]
                unit="kWh",
                rationale="Bool invalid.",
            )


# ── 9. compliance.py ─────────────────────────────────────────────────────────


class TestComplianceSchemas:
    def test_valid_report_preserves_aliases_and_empty_defaults(self) -> None:
        rule_by_alias = ExtractedRule.model_validate(
            {"if": "", "then": "", "confidence": 0.9}
        )
        rule_by_name = ExtractedRule(
            if_condition="price > 0.30", then_action="discharge", confidence=0.85
        )
        assert rule_by_alias.confidence == 0.9
        assert rule_by_name.then_action == "discharge"

        report = ComplianceReportResponse(
            report_id="compliance-1-20260501",
            generated_at=NOW.isoformat(),
            simulation_id=1,
            metadata=ComplianceMetadata(
                simulation_id=1,
                algorithm="SAC",
                status="COMPLETED",
                created_at=NOW,
                completed_at=NOW,
                strategy_id=2,
            ),
            algorithm_summary=AlgorithmSummary(
                algorithm_used="SAC",
                algorithm_type="Deep Reinforcement Learning",
                objective="Minimize electricity cost",
                constraints_satisfied=True,
                violations=0,
                total_cost_eur=-12.5,  # Export revenue > import cost
                solve_time_s=0.4,
                optimality_gap_pct=-0.1,
            ),
            shap_summary=ShapSummary(
                available=True,
                top_features=[ShapFeature(feature="price", importance=-0.45)],
            ),
            extracted_rules=ExtractedRulesSummary(
                available=True,
                rules=[rule_by_alias, rule_by_name],
                total_rules=2,
                fidelity_score=0.95,
            ),
            override_history=OverrideHistory(
                available=True,
                total_overrides=1,
                overrides=[OverrideEntry(action="")],
                human_oversight_active=True,
            ),
            compliance_checklist=ComplianceChecklist(
                checks=[ComplianceCheck(requirement="Art. 11", status="completed")]
            ),
        )
        assert report.shap_summary is not None
        assert report.shap_summary.disclaimer == ""
        assert ComplianceChecklistResponse().checks == []

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite_across_models(self, bad: float) -> None:
        with pytest.raises(ValidationError):
            AlgorithmSummary(
                algorithm_used="MILP",
                algorithm_type="Mathematical Optimization",
                objective="Minimize cost",
                constraints_satisfied=True,
                total_cost_eur=bad,
            )
        with pytest.raises(ValidationError):
            ShapFeature(feature="price", importance=bad)
        with pytest.raises(ValidationError):
            ExtractedRule(if_condition="a", then_action="b", confidence=bad)
        with pytest.raises(ValidationError):
            ExtractedRulesSummary(available=True, fidelity_score=bad)

    def test_rejects_out_of_range_blank_and_bool(self) -> None:
        with pytest.raises(ValidationError):
            AlgorithmSummary(
                algorithm_used="MILP",
                algorithm_type="Mathematical Optimization",
                objective="Minimize cost",
                constraints_satisfied=True,
                violations=-1,
            )
        with pytest.raises(ValidationError):
            AlgorithmSummary(
                algorithm_used="MILP",
                algorithm_type="Mathematical Optimization",
                objective="Minimize cost",
                constraints_satisfied=True,
                solve_time_s=-0.1,
            )
        with pytest.raises(ValidationError):
            ExtractedRule(if_condition="a", then_action="b", confidence=1.2)
        with pytest.raises(ValidationError):
            ExtractedRulesSummary(available=True, fidelity_score=-0.01)
        with pytest.raises(ValidationError):
            ComplianceCheck(requirement="   ", status="completed")
        with pytest.raises(ValidationError):
            ShapFeature(feature="price", importance=True)  # type: ignore[arg-type]


# ── 10. explanation.py ───────────────────────────────────────────────────────


class TestExplanationSchemas:
    def test_valid_explanation_models_and_orm_serialization(self) -> None:
        assert ShapExplanationRequest(hours=[0, 23, 8759]).hours == [0, 23, 8759]

        shap_row = SimpleNamespace(
            id=1,
            simulation_id=2,
            algorithm="sac",
            state_hash="abc123",
            feature_importance={"price": -0.4, "soc": 0.3},
            top_features=["price", "soc"],
            computation_time_s=None,
            shap_method="KernelExplainer",
            created_at=NOW,
            expires_at=None,
        )
        shap_resp = ShapExplanationResponse.model_validate(shap_row)
        assert shap_resp.feature_importance["price"] == -0.4

        cf_row = SimpleNamespace(
            id=1,
            simulation_id=2,
            original_params={"battery_capacity": 10.0},
            counterfactual_params={"battery_capacity": 20.0},
            original_cost=100.0,
            counterfactual_cost=85.0,
            cost_delta=-15.0,
            cost_delta_pct=-15.0,
            kpi_deltas={"self_consumption": 0.05},
            created_at=NOW,
        )
        cf_resp = CounterfactualResponse.model_validate(cf_row)
        assert cf_resp.cost_delta == -15.0

        decision_row = SimpleNamespace(
            id=1,
            simulation_id=2,
            user_id=3,
            decision_type="override",
            algorithm="human_override",
            input_data={"flag": True, "note": None, "values": [1, 2.5]},
            output_decision={"battery_kw": -3.0},
            human_override=True,
            override_reason="Scheduled maintenance window",
            override_by_user_id=3,
            decision_timestamp=NOW,
        )
        assert AIDecisionResponse.model_validate(decision_row).human_override is True

        # Extra key like metrics_source from AlgorithmRecommendation.to_dict() stays compatible
        rec = AlgorithmRecommendationResponse.model_validate(
            {
                "algorithm": "SAC",
                "label": "SAC (Deep RL)",
                "confidence": 0.9,
                "rationale": "Fast inference",
                "is_recommended": True,
                "estimated_optimality_pct": 96.5,
                "estimated_runtime_s": 0.005,
                "scope_compatibility": "BUILDING",
                "metrics_source": "heuristic_prior",
            }
        )
        assert rec.confidence == 0.9

        summary_resp = ShapSummaryResponse(
            simulation_id=2,
            algorithm="sac",
            feature_summary=[
                FeatureImportanceSummary(
                    feature_name="price",
                    mean_importance=-0.4,
                    std_importance=0.06,
                    rank=1,
                )
            ],
            num_hours_explained=24,
            total_computation_time_s=1.2,
            created_at=NOW,
        )
        assert summary_resp.feature_summary[0].rank == 1

        hourly = HourlyExplanationResponse(
            simulation_id=2,
            hour=0,
            level="detailed",
            explanation="Battery discharged due to high tariff.",
            template_used="battery_discharge_high_price",
            used_fallback=False,
            context={"price": 0.35, "soc": 0.8, "active": True, "meta": None},
        )
        assert hourly.hour == 0

        scen_req = ScenarioRecommendationRequest(environment_id=5)
        assert scen_req.horizon_hours == 24
        scen_resp = ScenarioRecommendationResponse(
            environment_id=5,
            recommendations=[rec],
            scenario_summary={"num_buildings": 2, "has_battery": True},
        )
        assert scen_resp.environment_id == 5

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite_scalars_dicts_lists_and_deep_payloads(
        self, bad: float
    ) -> None:
        with pytest.raises(ValidationError):
            CounterfactualRequest(parameter="battery_capacity", value=bad)
        with pytest.raises(ValidationError):
            CounterfactualRequest(
                parameter="ev_charging_shift",
                value=1.0,
                ev_load_profile=[1.0, bad],
            )
        with pytest.raises(ValidationError):
            AIDecisionOverrideRequest(
                override_reason="Grid maintenance scheduled",
                new_parameters={"battery_kw": bad},
            )
        with pytest.raises(ValidationError):
            ShapExplanationResponse(
                id=1,
                simulation_id=1,
                algorithm="sac",
                state_hash="h",
                feature_importance={"price": bad},
                top_features=["price"],
                computation_time_s=1.0,
                shap_method="KernelExplainer",
                created_at=NOW,
                expires_at=None,
            )
        with pytest.raises(ValidationError):
            AIDecisionResponse(
                id=1,
                simulation_id=1,
                user_id=1,
                decision_type="override",
                algorithm="sac",
                input_data=_deep_nested_dict(1500, bad),
                output_decision={},
                human_override=False,
                override_reason=None,
                override_by_user_id=None,
                decision_timestamp=NOW,
            )
        with pytest.raises(ValidationError):
            HourlyExplanationResponse(
                simulation_id=1,
                hour=0,
                level="detailed",
                explanation="Text",
                template_used=None,
                used_fallback=True,
                context={"nested": {"price": bad}},
            )
        with pytest.raises(ValidationError):
            ScenarioRecommendationResponse(
                environment_id=1,
                recommendations=[],
                scenario_summary={"battery_capacity_kwh": bad},
            )

    def test_rejects_blank_bounds_and_bool_bypasses(self) -> None:
        # 10 spaces must NOT bypass min_length=10!
        with pytest.raises(ValidationError):
            AIDecisionOverrideRequest(
                override_reason="          ",
                new_parameters={"p": 1.0},
            )
        with pytest.raises(ValidationError):
            AIDecisionOverrideRequest(
                override_reason="Valid operator override reason",
                new_parameters={"   ": 1.0},
            )
        with pytest.raises(ValidationError):
            AIDecisionOverrideRequest(
                override_reason="Valid operator override reason",
                new_parameters={"p": True},  # type: ignore[dict-item]
            )
        with pytest.raises(ValidationError):
            ShapExplanationRequest(hours=[-1])
        with pytest.raises(ValidationError):
            ShapExplanationRequest(hours=[8784])
        with pytest.raises(ValidationError):
            ShapExplanationRequest(hours=[True])  # type: ignore[list-item]
        with pytest.raises(ValidationError):
            CounterfactualRequest(parameter="   ", value=10.0)
        with pytest.raises(ValidationError):
            CounterfactualRequest(parameter="battery_capacity", value=False)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            ScenarioRecommendationRequest(environment_id=0)
        with pytest.raises(ValidationError):
            ScenarioRecommendationRequest(environment_id=True)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            FeatureImportanceSummary(
                feature_name="price",
                mean_importance=0.1,
                std_importance=-0.01,
                rank=1,
            )
        with pytest.raises(ValidationError):
            FeatureImportanceSummary(
                feature_name="price",
                mean_importance=0.1,
                std_importance=0.01,
                rank=0,
            )


# ── 11. explanation_artifact.py ──────────────────────────────────────────────


class TestExplanationArtifactSchemas:
    def test_valid_artifact_schemas_and_orm_serialization(self) -> None:
        create = ArtifactCreate(
            experiment_id=10,
            workload="forecasting",
            target="Realisatie [kWh]",
        )
        assert create.scope == "global"

        artifact_row = SimpleNamespace(
            id=1,
            experiment_id=10,
            workspace_id=2,
            version=1,
            workload="forecasting",
            target="load",
            scope="global",
            provider="temporal_perturbation",
            method_version="1.0",
            status="ready",
            quality_summary={"mae": 1.2, "ok": True, "note": None},
            error=None,
            created_at=NOW,
        )
        assert ArtifactResponse.model_validate(artifact_row).version == 1

        block_row = SimpleNamespace(
            id=1,
            artifact_id=1,
            block_id="residuals",
            kind="residuals",
            method="direct",
            target="load",
            units="",  # Dimensionless empty units allowed
            scope="global",
            inline_payload={"values": [0.1, -0.2]},
            payload_ref=None,
            quality={"coverage": 0.9},
            provenance={"seed": 42},
        )
        assert BlockResponse.model_validate(block_row).block_id == "residuals"

        ev = EvidenceBlock(
            block_id="residuals",
            kind="residuals",
            method="direct",
            method_version="1.0",
            target="load",
            units="kWh",
            scope="global",
            inline_payload={"values": [1.0, 2.0]},
        )
        assert ev.provenance == {}

        qm = QualityMetric(
            name="r2",
            direction="higher_is_better",
            value=-0.15,  # Negative R² is valid
            threshold=0.5,
            sample_count=0,
        )
        assert qm.value == -0.15

        sel = SelectionRequest(
            artifact_version=1,
            target="load",
            start="2026-05-01T00:00:00Z",
            end="2026-05-02T00:00:00Z",
            cohort="weekday",
        )
        assert sel.cohort == "weekday"

        prop_create = CounterfactualProposalCreate(
            baseline_experiment_id=10,
            parameter_changes={"battery_kwh": 20.0, "active": True},
        )
        assert prop_create.held_fixed == {}

        prop_row = SimpleNamespace(
            id=1,
            baseline_experiment_id=10,
            version=1,
            content_hash="sha256:abc",
            parameter_changes={"battery_kwh": 20.0},
            held_fixed={},
            constraints={"max_kw": 50.0},
            state="draft",
            created_at=NOW,
        )
        assert CounterfactualProposalResponse.model_validate(prop_row).version == 1

        run_req = CounterfactualRunRequest(
            proposal_version=1,
            proposal_hash="sha256:abc",
            idempotency_key="idem-1",
        )
        assert run_req.proposal_version == 1

        run_row = SimpleNamespace(
            id=1,
            proposal_id=1,
            status="queued",
            idempotency_key="idem-1",
            created_at=NOW,
        )
        assert CounterfactualRunResponse.model_validate(run_row).status == "queued"

    @pytest.mark.parametrize("bad", NON_FINITE_FLOATS)
    def test_rejects_non_finite_in_payloads_and_metrics(self, bad: float) -> None:
        with pytest.raises(ValidationError):
            QualityMetric(name="mae", direction="lower_is_better", value=bad)
        with pytest.raises(ValidationError):
            QualityMetric(
                name="mae", direction="lower_is_better", value=1.0, threshold=bad
            )
        with pytest.raises(ValidationError):
            ArtifactResponse(
                id=1,
                experiment_id=1,
                workspace_id=1,
                version=1,
                workload="forecasting",
                target="load",
                scope="global",
                provider="p",
                method_version="1",
                status="ready",
                quality_summary={"nested": [bad]},
                created_at=NOW,
            )
        with pytest.raises(ValidationError):
            EvidenceBlock(
                block_id="residuals",
                kind="residuals",
                method="direct",
                method_version="1.0",
                target="load",
                units="kWh",
                scope="global",
                inline_payload=_deep_nested_dict(1500, bad),
            )
        with pytest.raises(ValidationError):
            CounterfactualProposalCreate(
                baseline_experiment_id=1,
                parameter_changes={"a": {"b": [bad]}},
            )
        with pytest.raises(ValidationError):
            CounterfactualProposalCreate(
                baseline_experiment_id=1,
                parameter_changes={"a": 1.0},
                held_fixed={"h": bad},
            )
        with pytest.raises(ValidationError):
            CounterfactualProposalCreate(
                baseline_experiment_id=1,
                parameter_changes={"a": 1.0},
                constraints={"c": bad},
            )

    def test_cyclic_payload_does_not_infinite_loop(self) -> None:
        cyclic_valid: dict[str, Any] = {"ok": 1.0}
        cyclic_valid["self"] = cyclic_valid
        prop = CounterfactualProposalCreate(
            baseline_experiment_id=1,
            parameter_changes=cyclic_valid,
        )
        assert prop.parameter_changes["ok"] == 1.0

        cyclic_bad: dict[str, Any] = {"bad": math.nan}
        cyclic_bad["self"] = cyclic_bad
        with pytest.raises(ValidationError):
            CounterfactualProposalCreate(
                baseline_experiment_id=1,
                parameter_changes=cyclic_bad,
            )

    def test_rejects_bounds_blank_strings_and_bools(self) -> None:
        with pytest.raises(ValidationError):
            ArtifactCreate(experiment_id=0, workload="forecasting", target="load")
        with pytest.raises(ValidationError):
            ArtifactCreate(experiment_id=1, workload="   ", target="load")
        with pytest.raises(ValidationError):
            QualityMetric(
                name="mae",
                direction="lower_is_better",
                value=1.0,
                sample_count=-1,
            )
        with pytest.raises(ValidationError):
            QualityMetric(
                name="mae",
                direction="lower_is_better",
                value=True,  # type: ignore[arg-type]
            )
        with pytest.raises(ValidationError):
            SelectionRequest(artifact_version=0, target="load")
        with pytest.raises(ValidationError):
            SelectionRequest(artifact_version=1, target="load", cohort="   ")
        with pytest.raises(ValidationError):
            CounterfactualRunRequest(
                proposal_version=0,
                proposal_hash="h",
                idempotency_key="k",
            )
        with pytest.raises(ValidationError):
            CounterfactualRunRequest(
                proposal_version=1,
                proposal_hash="   ",
                idempotency_key="k",
            )
        with pytest.raises(ValidationError):
            CounterfactualRunRequest(
                proposal_version=1,
                proposal_hash="h",
                idempotency_key="   ",
            )
        with pytest.raises(ValidationError):
            CounterfactualRunRequest(
                proposal_version=True,  # type: ignore[arg-type]
                proposal_hash="h",
                idempotency_key="k",
            )
