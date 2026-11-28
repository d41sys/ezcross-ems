"""Unit tests for Phase 4 template-based explanation generation."""

from app.services.explanation.templates import (
    ExplanationContext,
    ExplanationTemplate,
)


class TestExplanationTemplates:
    """Tests for explanation template selection and rendering."""

    def test_battery_discharge_high_price_simple(self):
        """Test battery discharge template with high price (simple)."""
        context = ExplanationContext(
            hour=18,
            price=0.35,
            soc=0.70,
            action="discharge",
            power_kw=5.0,
            cost_impact=-1.25,
            demand_kw=6.0,
            pv_kw=1.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )

        explanation = ExplanationTemplate.generate(context, level="simple")

        assert "18:00" in explanation
        assert "discharged" in explanation
        assert "0.350" in explanation
        assert "saving" in explanation or "saved" in explanation

    def test_battery_charge_low_price_simple(self):
        """Test battery charge template with low price (simple)."""
        context = ExplanationContext(
            hour=2,
            price=0.12,
            soc=0.30,
            action="charge",
            power_kw=4.5,
            cost_impact=0.54,
            demand_kw=0.0,
            pv_kw=0.0,
            grid_import_kw=4.5,
            grid_export_kw=0.0,
        )

        explanation = ExplanationTemplate.generate(context, level="simple")

        assert "2:00" in explanation
        assert "charged" in explanation
        assert "0.120" in explanation
        assert "low" in explanation

    def test_battery_charge_from_excess_pv(self):
        """Test battery charging from excess PV generation."""
        context = ExplanationContext(
            hour=12,
            price=0.25,
            soc=0.50,
            action="charge",
            power_kw=3.0,
            cost_impact=0.0,
            demand_kw=2.0,
            pv_kw=5.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )

        explanation = ExplanationTemplate.generate(context, level="simple")

        assert "12:00" in explanation
        assert "charged" in explanation
        assert "excess PV" in explanation or "surplus" in explanation

    def test_grid_export_from_excess_pv(self):
        """Test grid export when PV exceeds demand."""
        context = ExplanationContext(
            hour=13,
            price=0.20,
            soc=None,
            action="idle",
            power_kw=0.0,
            cost_impact=-0.60,
            demand_kw=3.0,
            pv_kw=6.0,
            grid_import_kw=0.0,
            grid_export_kw=3.0,
        )

        explanation = ExplanationTemplate.generate(context, level="simple")

        assert "13:00" in explanation
        assert "3.0" in explanation
        assert "exported" in explanation
        assert "earning" in explanation or "earned" in explanation

    def test_grid_import_demand_shortfall(self):
        """Test grid import when demand exceeds PV."""
        context = ExplanationContext(
            hour=20,
            price=0.28,
            soc=None,
            action="idle",
            power_kw=0.0,
            cost_impact=1.12,
            demand_kw=5.0,
            pv_kw=1.0,
            grid_import_kw=4.0,
            grid_export_kw=0.0,
        )

        explanation = ExplanationTemplate.generate(context, level="simple")

        assert "20:00" in explanation
        assert "4.0" in explanation
        assert "imported" in explanation
        assert "shortfall" in explanation

    def test_battery_idle_balanced(self):
        """Test battery idle when demand is balanced."""
        context = ExplanationContext(
            hour=10,
            price=0.22,
            soc=0.60,
            action="idle",
            power_kw=0.0,
            cost_impact=0.0,
            demand_kw=4.0,
            pv_kw=4.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )

        explanation = ExplanationTemplate.generate(context, level="simple")

        assert "10:00" in explanation
        assert "idle" in explanation
        assert "60%" in explanation

    def test_detailed_explanation(self):
        """Test detailed explanation includes extra context."""
        context = ExplanationContext(
            hour=18,
            price=0.35,
            soc=0.80,
            action="discharge",
            power_kw=5.0,
            cost_impact=-1.75,
            demand_kw=6.0,
            pv_kw=1.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )

        detailed = ExplanationTemplate.generate(context, level="detailed")
        simple = ExplanationTemplate.generate(context, level="simple")

        assert len(detailed) > len(simple)
        assert "price" in detailed.lower()
        assert "80%" in detailed

    def test_template_matching_discharge(self):
        """Test template category matching for discharge."""
        ctx = ExplanationContext(
            hour=0,
            price=0.3,
            soc=0.7,
            action="discharge",
            power_kw=5.0,
            cost_impact=0.0,
            demand_kw=5.0,
            pv_kw=0.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )
        assert ExplanationTemplate.match_template(ctx) == "battery_discharge"

    def test_template_matching_charge(self):
        """Test template category matching for charge."""
        ctx = ExplanationContext(
            hour=0,
            price=0.1,
            soc=0.3,
            action="charge",
            power_kw=4.0,
            cost_impact=0.0,
            demand_kw=0.0,
            pv_kw=0.0,
            grid_import_kw=4.0,
            grid_export_kw=0.0,
        )
        assert ExplanationTemplate.match_template(ctx) == "battery_charge"

    def test_template_matching_export(self):
        """Test template category matching for grid export."""
        ctx = ExplanationContext(
            hour=0,
            price=0.2,
            soc=None,
            action="idle",
            power_kw=0.0,
            cost_impact=0.0,
            demand_kw=2.0,
            pv_kw=5.0,
            grid_import_kw=0.0,
            grid_export_kw=3.0,
        )
        assert ExplanationTemplate.match_template(ctx) == "grid_export"

    def test_template_matching_import(self):
        """Test template category matching for grid import."""
        ctx = ExplanationContext(
            hour=0,
            price=0.25,
            soc=None,
            action="idle",
            power_kw=0.0,
            cost_impact=0.0,
            demand_kw=5.0,
            pv_kw=1.0,
            grid_import_kw=4.0,
            grid_export_kw=0.0,
        )
        assert ExplanationTemplate.match_template(ctx) == "grid_import"

    def test_template_matching_balanced(self):
        """Test template category matching for balanced state."""
        ctx = ExplanationContext(
            hour=0,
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
        assert ExplanationTemplate.match_template(ctx) == "balanced"

    def test_template_coverage_metadata(self):
        """Test template coverage metadata."""
        coverage = ExplanationTemplate.get_template_coverage()

        assert "battery_discharge" in coverage
        assert "battery_charge" in coverage
        assert "grid_export" in coverage
        assert "grid_import" in coverage
        assert "balanced" in coverage
        assert coverage["coverage_target_pct"] == "80"
        assert coverage["fallback"] == "SHAP feature importance summary"

    def test_no_battery_context(self):
        """Test explanation for system without battery."""
        context = ExplanationContext(
            hour=14,
            price=0.18,
            soc=None,
            action="idle",
            power_kw=0.0,
            cost_impact=0.36,
            demand_kw=2.0,
            pv_kw=1.5,
            grid_import_kw=0.5,
            grid_export_kw=0.0,
        )

        explanation = ExplanationTemplate.generate(context, level="simple")
        assert "14:00" in explanation

    def test_high_soc_context_detailed(self):
        """Test explanation mentions high SOC in detailed mode."""
        context = ExplanationContext(
            hour=15,
            price=0.20,
            soc=0.85,
            action="idle",
            power_kw=0.0,
            cost_impact=0.0,
            demand_kw=3.0,
            pv_kw=3.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
        )

        detailed = ExplanationTemplate.generate(context, level="detailed")
        assert "85%" in detailed
        assert "high" in detailed.lower()

    def test_low_soc_context_detailed(self):
        """Test explanation mentions low SOC in detailed mode."""
        context = ExplanationContext(
            hour=6,
            price=0.15,
            soc=0.25,
            action="charge",
            power_kw=3.0,
            cost_impact=0.45,
            demand_kw=0.0,
            pv_kw=0.0,
            grid_import_kw=3.0,
            grid_export_kw=0.0,
        )

        detailed = ExplanationTemplate.generate(context, level="detailed")
        assert "25%" in detailed
        assert "low" in detailed.lower()
