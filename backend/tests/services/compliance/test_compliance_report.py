"""Tests for EU AI Act compliance report generator.

Phase 5: Unit tests for ComplianceReportGenerator covering all report sections,
error paths, and edge cases.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.enums import SimulationStatus
from app.services.compliance.compliance_report import (
    ComplianceReportGenerator,
    get_compliance_report_generator,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_UNSET = object()  # sentinel for "truly no KPIs" (distinct from None default)


def _make_mock_simulation(
    simulation_id: int = 1,
    status: SimulationStatus = SimulationStatus.COMPLETED,
    algorithm: str = "SAC",
    kpis: dict | object = _UNSET,
    created_at: datetime | None = None,
    completed_at: datetime | None = None,
) -> MagicMock:
    """Create a mock Simulation instance with minimal required attributes."""
    if kpis is _UNSET:
        kpis = {
            "total_cost_eur": 125.50,
            "solve_time_s": 3.45,
            "violations": 0,
            "optimality_gap_pct": 2.1,
            "extracted_rules": [
                {
                    "condition": "price > 0.25",
                    "action": "discharge battery",
                    "confidence": 0.92,
                },
                {
                    "condition": "soc < 0.2 AND price < 0.15",
                    "action": "charge battery",
                    "confidence": 0.88,
                },
            ],
            "fidelity_score": 0.95,
        }
    if created_at is None:
        created_at = datetime(2026, 7, 1, 10, 0, 0, tzinfo=UTC)
    if completed_at is None:
        completed_at = datetime(2026, 7, 1, 10, 5, 0, tzinfo=UTC)

    sim = MagicMock()
    sim.id = simulation_id
    sim.strategy_id = 42
    sim.status = status
    sim.algorithm_used = algorithm
    sim.kpis = kpis
    sim.created_at = created_at
    sim.completed_at = completed_at
    return sim


def _make_mock_shap_explanation(
    feature_importance: dict | None = None,
    shap_method: str = "TreeExplainer",
) -> MagicMock:
    """Create a mock ShapExplanation instance."""
    if feature_importance is None:
        feature_importance = {
            "price": 0.45,
            "soc": 0.30,
            "pv_kw": 0.15,
            "load_kw": 0.08,
            "hour": 0.02,
        }

    exp = MagicMock()
    exp.feature_importance = feature_importance
    exp.shap_method = shap_method
    exp.created_at = datetime(2026, 7, 1, 10, 5, 30, tzinfo=UTC)
    return exp


def _make_mock_ai_decision(
    simulation_id: int = 1,
    decision_type: str = "optimization",
    algorithm: str = "SAC",
    human_override: bool = True,
    override_reason: str = "User chose different setpoint",
    override_by: int = 1,
) -> MagicMock:
    """Create a mock AIDecision instance."""
    dec = MagicMock()
    dec.id = 1
    dec.simulation_id = simulation_id
    dec.algorithm = algorithm
    dec.decision_type = decision_type
    dec.human_override = human_override
    dec.override_reason = override_reason
    dec.override_by_user_id = override_by
    dec.override_timestamp = datetime(2026, 7, 1, 10, 6, 0, tzinfo=UTC)
    return dec


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_db() -> AsyncMock:
    """Mock database session.

    ``mock_db.execute.return_value`` is forced to a plain ``MagicMock`` because
    in Python 3.14 ``AsyncMock`` auto-generates ``AsyncMock`` children for all
    attributes — including ``return_value``.  SQLAlchemy's async ``Result`` object
    exposes ``scalar_one_or_none()`` and ``scalars()`` as *synchronous* methods,
    so we must return a sync ``MagicMock`` to avoid ``await`` mismatches.
    """
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    return db


@pytest.fixture
def generator(mock_db: AsyncMock) -> ComplianceReportGenerator:
    """ComplianceReportGenerator with mocked DB."""
    return ComplianceReportGenerator(db=mock_db)


# ---------------------------------------------------------------------------
# Report generation — main path
# ---------------------------------------------------------------------------


class TestGenerateReport:
    """Main generate_report() behaviour."""

    @pytest.mark.asyncio
    async def test_generate_full_report(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Generate a complete report with all sections."""
        sim = _make_mock_simulation()
        mock_db.execute.return_value.scalar_one_or_none.return_value = sim

        # Mock shap query
        shap_explanation = _make_mock_shap_explanation()
        # We need three separate execute() calls: one for Simulation,
        # one for ShapExplanation, one for AIDecision. Use side_effect to chain.
        # NOTE: All result objects must be plain MagicMock (not AsyncMock) because
        # scalar_one_or_none() and scalars() are synchronous methods on the real
        # SQLAlchemy Result — Python 3.14 AsyncMock auto-children are async.
        mock_shap_result = MagicMock()
        mock_shap_result.scalar_one_or_none.return_value = shap_explanation

        override = _make_mock_ai_decision()
        mock_override_result = MagicMock()
        mock_override_result.scalars.return_value.all.return_value = [override]

        mock_db.execute = AsyncMock(
            side_effect=[
                mock_db.execute.return_value,
                mock_shap_result,
                mock_override_result,
            ]
        )

        report = await generator.generate_report(
            simulation_id=1,
            include_shap=True,
            include_rules=True,
            include_override_history=True,
        )

        assert report["simulation_id"] == 1
        assert "report_id" in report
        assert report["report_id"].startswith("compliance-1-")
        assert "generated_at" in report
        assert "metadata" in report
        assert "algorithm_summary" in report
        assert "shap_summary" in report
        assert "extracted_rules" in report
        assert "override_history" in report
        assert "compliance_checklist" in report

        # Validate SHAP summary
        shap = report["shap_summary"]
        assert shap["available"] is True
        assert len(shap["top_features"]) == 5

        # Validate rules
        rules = report["extracted_rules"]
        assert rules["available"] is True
        assert len(rules["rules"]) == 2
        assert rules["total_rules"] == 2

        # Validate override history
        overrides = report["override_history"]
        assert overrides["available"] is True
        assert len(overrides["overrides"]) == 1
        assert overrides["total_overrides"] == 1
        assert overrides["human_oversight_active"] is True

        # Validate checklist
        checklist = report["compliance_checklist"]
        assert checklist["regulation"] == "EU AI Act (Regulation 2024/1689)"
        assert checklist["risk_category"] == "High-risk AI system"
        assert len(checklist["checks"]) == 5
        for check in checklist["checks"]:
            assert "requirement" in check
            assert "status" in check
            assert "details" in check

    @pytest.mark.asyncio
    async def test_generate_report_minimal(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Generate report without optional SHAP, rules, or override sections."""
        sim = _make_mock_simulation()
        mock_db.execute.return_value.scalar_one_or_none.return_value = sim

        report = await generator.generate_report(
            simulation_id=1,
            include_shap=False,
            include_rules=False,
            include_override_history=False,
        )

        assert report["simulation_id"] == 1
        assert "shap_summary" not in report
        assert "extracted_rules" not in report
        assert "override_history" not in report
        assert "compliance_checklist" in report

    @pytest.mark.asyncio
    async def test_generate_report_simulation_not_found(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Raise ValueError when simulation does not exist."""
        mock_db.execute.return_value.scalar_one_or_none.return_value = None

        with pytest.raises(ValueError, match="Simulation 999 not found"):
            await generator.generate_report(simulation_id=999)

    @pytest.mark.asyncio
    async def test_generate_report_not_completed(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Raise ValueError when simulation is not yet complete."""
        sim = _make_mock_simulation(status=SimulationStatus.RUNNING)
        mock_db.execute.return_value.scalar_one_or_none.return_value = sim

        with pytest.raises(ValueError, match="Simulation 1 is not complete"):
            await generator.generate_report(simulation_id=1)


# ---------------------------------------------------------------------------
# Metadata section
# ---------------------------------------------------------------------------


class TestBuildMetadata:
    """_build_metadata() behaviour."""

    def test_metadata_fields(self, generator: ComplianceReportGenerator) -> None:
        """Verify all metadata fields are populated."""
        sim = _make_mock_simulation()
        meta = generator._build_metadata(sim)

        assert meta["simulation_id"] == 1
        assert meta["algorithm"] == "SAC"
        assert meta["status"] == "COMPLETED"
        assert meta["created_at"] is not None
        assert meta["completed_at"] is not None
        assert meta["strategy_id"] == 42

    def test_metadata_null_status(self, generator: ComplianceReportGenerator) -> None:
        """Handle simulation with None status."""
        sim = _make_mock_simulation()
        sim.status = None
        meta = generator._build_metadata(sim)
        assert meta["status"] == "Unknown"

    def test_metadata_null_algorithm(
        self, generator: ComplianceReportGenerator
    ) -> None:
        """Handle simulation with None algorithm."""
        sim = _make_mock_simulation()
        sim.algorithm_used = None
        meta = generator._build_metadata(sim)
        assert meta["algorithm"] == "Unknown"

    def test_metadata_null_timestamps(
        self, generator: ComplianceReportGenerator
    ) -> None:
        """Handle simulation with None timestamps."""
        sim = _make_mock_simulation()
        sim.created_at = None
        sim.completed_at = None
        meta = generator._build_metadata(sim)
        assert meta["created_at"] is None
        assert meta["completed_at"] is None


# ---------------------------------------------------------------------------
# Algorithm summary section
# ---------------------------------------------------------------------------


class TestBuildAlgorithmSummary:
    """_build_algorithm_summary() behaviour."""

    def test_drl_algorithm(self, generator: ComplianceReportGenerator) -> None:
        """SAC should be classified as Deep Reinforcement Learning."""
        sim = _make_mock_simulation(algorithm="SAC")
        summary = generator._build_algorithm_summary(sim)
        assert summary["algorithm_type"] == "Deep Reinforcement Learning"

    @pytest.mark.parametrize("algo", ["PPO", "sac", "ppo"])
    def test_drl_algorithms(
        self, generator: ComplianceReportGenerator, algo: str
    ) -> None:
        """Multiple RL algorithm name variants classified correctly."""
        sim = _make_mock_simulation(algorithm=algo)
        summary = generator._build_algorithm_summary(sim)
        assert summary["algorithm_type"] == "Deep Reinforcement Learning"

    @pytest.mark.parametrize("algo", ["MILP", "milp", "qmix", "mpc", "hybrid_milp"])
    def test_optimization_algorithms(
        self, generator: ComplianceReportGenerator, algo: str
    ) -> None:
        """Deterministic algorithms classified as Mathematical Optimization."""
        sim = _make_mock_simulation(algorithm=algo)
        summary = generator._build_algorithm_summary(sim)
        assert summary["algorithm_type"] == "Mathematical Optimization"

    def test_heuristic_algorithm(self, generator: ComplianceReportGenerator) -> None:
        """Rule-based should be classified as Heuristic."""
        sim = _make_mock_simulation(algorithm="RULE_BASED")
        summary = generator._build_algorithm_summary(sim)
        assert summary["algorithm_type"] == "Heuristic"

    def test_unknown_algorithm(self, generator: ComplianceReportGenerator) -> None:
        """Unknown algorithm should fall back to Heuristic."""
        sim = _make_mock_simulation(algorithm="SOME_NEW_ALGO")
        summary = generator._build_algorithm_summary(sim)
        assert summary["algorithm_type"] == "Heuristic"

    def test_constraints_satisfied(self, generator: ComplianceReportGenerator) -> None:
        """Zero violations means constraints satisfied."""
        sim = _make_mock_simulation(kpis={"violations": 0})
        summary = generator._build_algorithm_summary(sim)
        assert summary["constraints_satisfied"] is True

    def test_constraints_violated(self, generator: ComplianceReportGenerator) -> None:
        """Non-zero violations means constraints not satisfied."""
        sim = _make_mock_simulation(kpis={"violations": 3})
        summary = generator._build_algorithm_summary(sim)
        assert summary["constraints_satisfied"] is False

    def test_kpis_empty(self, generator: ComplianceReportGenerator) -> None:
        """Handle empty KPIs gracefully."""
        sim = _make_mock_simulation(kpis={})
        summary = generator._build_algorithm_summary(sim)
        assert summary["violations"] == 0
        assert summary["total_cost_eur"] is None

    def test_kpis_none(self, generator: ComplianceReportGenerator) -> None:
        """Handle None KPIs gracefully."""
        sim = _make_mock_simulation(kpis=None)
        summary = generator._build_algorithm_summary(sim)
        assert summary["violations"] == 0
        assert summary["total_cost_eur"] is None


# ---------------------------------------------------------------------------
# SHAP summary section
# ---------------------------------------------------------------------------


class TestBuildShapSummary:
    """_build_shap_summary() async behaviour."""

    @pytest.mark.asyncio
    async def test_shap_available(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """SHAP summary includes top 5 features sorted by absolute importance."""
        # Create a mock with known importance (not pre-sorted)
        shap_explanation = _make_mock_shap_explanation(
            feature_importance={
                "load_kw": 0.08,
                "soc": 0.30,
                "hour": 0.02,
                "pv_kw": 0.15,
                "price": 0.45,
            }
        )
        mock_db.execute.return_value.scalar_one_or_none.return_value = shap_explanation

        result = await generator._build_shap_summary(_make_mock_simulation())

        assert result["available"] is True
        assert result["method"] == "TreeExplainer"
        assert len(result["top_features"]) == 5

        # Verify sorted by absolute importance descending
        importances = [f["importance"] for f in result["top_features"]]
        assert importances == sorted(importances, reverse=True)

        # Price should be top
        assert result["top_features"][0]["feature"] == "price"
        assert result["top_features"][0]["importance"] == 0.45

    @pytest.mark.asyncio
    async def test_shap_no_explanation(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Return available=False when no SHAP data exists."""
        mock_db.execute.return_value.scalar_one_or_none.return_value = None

        result = await generator._build_shap_summary(_make_mock_simulation())

        assert result["available"] is False
        assert "message" in result

    @pytest.mark.asyncio
    async def test_shap_empty_feature_importance(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Handle empty feature importance dict."""
        shap_explanation = _make_mock_shap_explanation(feature_importance={})
        mock_db.execute.return_value.scalar_one_or_none.return_value = shap_explanation

        result = await generator._build_shap_summary(_make_mock_simulation())

        assert result["available"] is True
        assert result["top_features"] == []


# ---------------------------------------------------------------------------
# Extracted rules section
# ---------------------------------------------------------------------------


class TestBuildExtractedRules:
    """_build_extracted_rules() behaviour."""

    def test_rules_available(self, generator: ComplianceReportGenerator) -> None:
        """Rules are formatted with condition, action, confidence."""
        sim = _make_mock_simulation()
        result = generator._build_extracted_rules(sim)

        assert result["available"] is True
        assert len(result["rules"]) == 2
        assert result["total_rules"] == 2

        first = result["rules"][0]
        assert first["if"] == "price > 0.25"
        assert first["then"] == "discharge battery"
        assert first["confidence"] == 0.92

    def test_rules_not_available(self, generator: ComplianceReportGenerator) -> None:
        """Return available=False when no rules in KPIs."""
        sim = _make_mock_simulation(kpis={})
        result = generator._build_extracted_rules(sim)
        assert result["available"] is False

    def test_rules_kpis_none(self, generator: ComplianceReportGenerator) -> None:
        """Handle None KPIs gracefully."""
        sim = _make_mock_simulation(kpis=None)
        result = generator._build_extracted_rules(sim)
        assert result["available"] is False

    def test_rules_empty_list(self, generator: ComplianceReportGenerator) -> None:
        """Handle empty rules list."""
        sim = _make_mock_simulation(kpis={"extracted_rules": []})
        result = generator._build_extracted_rules(sim)
        assert result["available"] is True
        assert result["total_rules"] == 0

    def test_rules_malformed_entries(
        self, generator: ComplianceReportGenerator
    ) -> None:
        """Handle malformed rule entries gracefully."""
        sim = _make_mock_simulation(
            kpis={
                "extracted_rules": [
                    {"condition": "good", "action": "ok", "confidence": 0.9},
                    "not a dict",
                    None,
                    42,
                ]
            }
        )
        result = generator._build_extracted_rules(sim)
        assert result["available"] is True
        assert result["total_rules"] == 1

    def test_rules_fidelity_score(self, generator: ComplianceReportGenerator) -> None:
        """Fidelity score from KPIs is included."""
        sim = _make_mock_simulation(
            kpis={
                "extracted_rules": [
                    {"condition": "x", "action": "y", "confidence": 0.9}
                ],
                "fidelity_score": 0.87,
            }
        )
        result = generator._build_extracted_rules(sim)
        assert result["fidelity_score"] == 0.87


# ---------------------------------------------------------------------------
# Override history section
# ---------------------------------------------------------------------------


class TestBuildOverrideHistory:
    """_build_override_history() async behaviour."""

    @pytest.mark.asyncio
    async def test_overrides_available(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Override history includes formatted override entries."""
        override = _make_mock_ai_decision()
        mock_db.execute.return_value.scalars.return_value.all.return_value = [override]

        result = await generator._build_override_history(_make_mock_simulation())

        assert result["available"] is True
        assert result["total_overrides"] == 1
        assert result["human_oversight_active"] is True

        entry = result["overrides"][0]
        assert entry["override_reason"] == "User chose different setpoint"
        assert entry["override_by_user_id"] == 1

    @pytest.mark.asyncio
    async def test_no_overrides(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Return available=True with empty list when no overrides exist."""
        mock_db.execute.return_value.scalars.return_value.all.return_value = []

        result = await generator._build_override_history(_make_mock_simulation())

        assert result["available"] is True
        assert result["total_overrides"] == 0
        assert result["human_oversight_active"] is False

    @pytest.mark.asyncio
    async def test_multiple_overrides(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Multiple overrides are all returned."""
        overrides = [
            _make_mock_ai_decision(override_reason="Override 1", override_by=1),
            _make_mock_ai_decision(override_reason="Override 2", override_by=2),
        ]
        mock_db.execute.return_value.scalars.return_value.all.return_value = overrides

        result = await generator._build_override_history(_make_mock_simulation())

        assert result["total_overrides"] == 2
        assert result["overrides"][0]["override_reason"] == "Override 1"
        assert result["overrides"][1]["override_reason"] == "Override 2"

    @pytest.mark.asyncio
    async def test_override_missing_fields(
        self, generator: ComplianceReportGenerator, mock_db: AsyncMock
    ) -> None:
        """Handle override entries with optional null fields."""
        override = _make_mock_ai_decision()
        override.override_reason = None
        override.override_by_user_id = None
        override.decision_timestamp = None

        mock_db.execute.return_value.scalars.return_value.all.return_value = [override]

        result = await generator._build_override_history(_make_mock_simulation())

        entry = result["overrides"][0]
        assert entry["override_reason"] is None
        assert entry["override_by_user_id"] is None
        assert entry["timestamp"] is None


# ---------------------------------------------------------------------------
# Compliance checklist
# ---------------------------------------------------------------------------


class TestBuildComplianceChecklist:
    """_build_compliance_checklist() behaviour."""

    def test_checklist_structure(self, generator: ComplianceReportGenerator) -> None:
        """Checklist contains all 5 EU AI Act requirements."""
        checklist = generator._build_compliance_checklist()

        assert checklist["regulation"] == "EU AI Act (Regulation 2024/1689)"
        assert checklist["risk_category"] == "High-risk AI system"
        assert len(checklist["checks"]) == 5

        # Verify all requirements are present
        requirements = {c["requirement"] for c in checklist["checks"]}
        assert "Technical documentation (Article 11)" in requirements
        assert "Transparency (Article 13)" in requirements
        assert "Human oversight (Article 14)" in requirements
        assert "Accuracy and robustness (Article 15)" in requirements
        assert "Risk management (Article 9)" in requirements

        # All checks marked as completed
        for check in checklist["checks"]:
            assert check["status"] == "completed"

        assert checklist["certification_status"] == "Self-assessed"
        assert "last_review_date" in checklist


# ---------------------------------------------------------------------------
# Factory function
# ---------------------------------------------------------------------------


class TestGetComplianceReportGenerator:
    """get_compliance_report_generator() factory behaviour."""

    def test_returns_generator_instance(self, mock_db: AsyncMock) -> None:
        """Factory returns a ComplianceReportGenerator instance."""
        gen = get_compliance_report_generator(mock_db)
        assert isinstance(gen, ComplianceReportGenerator)

    def test_uses_provided_db(self, mock_db: AsyncMock) -> None:
        """Factory passes the DB session to the generator."""
        gen = get_compliance_report_generator(mock_db)
        assert gen.db is mock_db
