"""Unit tests for template-based explanation generation (Phase 4)."""

from app.services.explanation.explanation_service import ExplanationService
from app.services.explanation.templates import (
    ExplanationContext,
    ExplanationTemplate,
)


class TestExplanationTemplates:
    """Tests for explanation template selection and rendering."""

    def test_battery_discharge_high_price_template(self):
        """Test battery discharge template with high price."""
        context = ExplanationContext(
            hour=18,
            price=0.35,
            soc=0.7,
            action="discharge",
            power_kw=5.0,
            cost_impact=-1.75,
            demand_kw=6.0,
            pv_kw=1.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )

        template_category = ExplanationTemplate.match_template(context)
        assert template_category == "battery_discharge"

        explanation = ExplanationTemplate.generate(context, level="simple")
        assert "discharged" in explanation.lower()
        assert "5.0" in explanation
        assert "€0.35" in explanation or "€0.350" in explanation

    def test_battery_charge_low_price_template(self):
        """Test battery charge template with low price."""
        context = ExplanationContext(
            hour=2,
            price=0.12,
            soc=0.3,
            action="charge",
            power_kw=4.5,
            cost_impact=0.54,
            demand_kw=0.0,
            pv_kw=0.0,
            grid_import_kw=4.5,
            grid_export_kw=0.0,
        )

        template_category = ExplanationTemplate.match_template(context)
        assert template_category == "battery_charge"

        explanation = ExplanationTemplate.generate(context, level="simple")
        assert "charged" in explanation.lower()
        assert "4.5" in explanation
        assert "low" in explanation.lower()

    def test_battery_charge_excess_pv_template(self):
        """Test battery charge from excess PV."""
        context = ExplanationContext(
            hour=12,
            price=0.25,
            soc=0.5,
            action="charge",
            power_kw=3.0,
            cost_impact=0.0,
            demand_kw=2.0,
            pv_kw=5.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )

        explanation = ExplanationTemplate.generate(context, level="simple")
        assert "charged" in explanation.lower()
        assert "pv" in explanation.lower()
        assert "excess" in explanation.lower()

    def test_grid_export_template(self):
        """Test grid export template."""
        context = ExplanationContext(
            hour=13,
            price=0.25,
            soc=None,
            action="idle",
            power_kw=0.0,
            cost_impact=-1.25,
            demand_kw=2.0,
            pv_kw=7.0,
            grid_import_kw=0.0,
            grid_export_kw=5.0,
        )

        template_category = ExplanationTemplate.match_template(context)
        assert template_category == "grid_export"

        explanation = ExplanationTemplate.generate(context, level="simple")
        assert "exported" in explanation.lower()
        assert "5.0" in explanation

    def test_grid_import_template(self):
        """Test grid import template."""
        context = ExplanationContext(
            hour=19,
            price=0.30,
            soc=None,
            action="idle",
            power_kw=0.0,
            cost_impact=1.5,
            demand_kw=7.0,
            pv_kw=2.0,
            grid_import_kw=5.0,
            grid_export_kw=0.0,
        )

        template_category = ExplanationTemplate.match_template(context)
        assert template_category == "grid_import"

        explanation = ExplanationTemplate.generate(context, level="simple")
        assert "imported" in explanation.lower()
        assert "5.0" in explanation

    def test_balanced_template(self):
        """Test balanced state template (no major actions)."""
        context = ExplanationContext(
            hour=12,
            price=0.25,
            soc=0.5,
            action="idle",
            power_kw=0.0,
            cost_impact=0.0,
            demand_kw=3.0,
            pv_kw=3.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )

        template_category = ExplanationTemplate.match_template(context)
        assert template_category == "balanced"

        explanation = ExplanationTemplate.generate(context, level="simple")
        assert "idle" in explanation.lower() or "balanced" in explanation.lower()

    def test_detailed_explanation(self):
        """Test detailed explanation includes extra context."""
        context = ExplanationContext(
            hour=18,
            price=0.40,
            soc=0.8,
            action="discharge",
            power_kw=6.0,
            cost_impact=-2.4,
            demand_kw=8.0,
            pv_kw=2.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )

        simple = ExplanationTemplate.generate(context, level="simple")
        detailed = ExplanationTemplate.generate(context, level="detailed")

        # Detailed should be longer and include more context
        assert len(detailed) > len(simple)
        assert "discharged" in detailed.lower()


class TestExplanationService:
    """Tests for the ExplanationService."""

    def test_recommend_algorithm_single_battery(self):
        """Test algorithm recommendation for single building with battery."""
        recommendation = ExplanationService.recommend_algorithm(
            num_assets=1,
            has_battery=True,
            battery_capacity_kwh=10.0,
            optimization_goal="cost",
        )

        assert recommendation["algorithm"] == "milp"
        assert recommendation["confidence"] >= 0.8
        assert "optimal" in recommendation["rationale"].lower()

    def test_recommend_algorithm_speed_priority(self):
        """Test algorithm recommendation with speed priority."""
        recommendation = ExplanationService.recommend_algorithm(
            num_assets=1,
            has_battery=True,
            battery_capacity_kwh=10.0,
            optimization_goal="speed",
        )

        assert recommendation["algorithm"] == "sac"
        assert "fast" in recommendation["rationale"].lower()

    def test_recommend_algorithm_no_assets(self):
        """Test algorithm recommendation when no controllable assets."""
        recommendation = ExplanationService.recommend_algorithm(
            num_assets=0,
            has_battery=False,
        )

        assert recommendation["algorithm"] == "rule_based"
        assert recommendation["confidence"] >= 0.9

    def test_recommend_algorithm_large_scenario(self):
        """Test algorithm recommendation for large multi-asset scenario."""
        recommendation = ExplanationService.recommend_algorithm(
            num_assets=10,
            has_battery=True,
            battery_capacity_kwh=50.0,
        )

        assert recommendation["algorithm"] == "sac"
        assert "scales" in recommendation["rationale"].lower()

    def test_explain_hour_discharge(self):
        """Test hourly explanation for battery discharge."""
        dispatch = {
            "grid_import_kw": 0.0,
            "grid_export_kw": 0.0,
            "battery_charge_kw": 0.0,
            "battery_discharge_kw": 5.0,
            "battery_soc": 0.7,
            "pv_kw": 1.0,
            "demand_kw": 6.0,
        }

        prices = [0.35] * 24

        result = ExplanationService.explain_hour_static(
            hour=18,
            dispatch=dispatch,
            prices=prices,
            level="simple",
        )

        assert result["hour"] == 18
        assert "explanation" in result
        assert "discharged" in result["explanation"].lower()
        assert result["confidence"] > 0.7
        assert result["state_snapshot"]["action"] == "discharge"

    def test_explain_hour_charge(self):
        """Test hourly explanation for battery charge."""
        dispatch = {
            "grid_import_kw": 2.0,
            "grid_export_kw": 0.0,
            "battery_charge_kw": 2.0,
            "battery_discharge_kw": 0.0,
            "battery_soc": 0.3,
            "pv_kw": 0.0,
            "demand_kw": 0.0,
        }

        prices = [0.10] * 24

        result = ExplanationService.explain_hour_static(
            hour=2,
            dispatch=dispatch,
            prices=prices,
            level="simple",
        )

        assert result["hour"] == 2
        assert "charged" in result["explanation"].lower()
        assert result["state_snapshot"]["action"] == "charge"

    def test_get_template_coverage(self):
        """Test template coverage statistics."""
        coverage = ExplanationService.get_template_coverage()

        assert "total_templates" in coverage
        assert "template_categories" in coverage
        assert coverage["target_coverage_pct"] == 80
        assert len(coverage["template_categories"]) >= 8
