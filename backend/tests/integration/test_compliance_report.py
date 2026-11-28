"""Integration tests for EU AI Act compliance report generator.

Phase 5: Test compliance report generation with real database.
"""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.explanation import AIDecision
from app.models.simulation import Simulation
from app.models.user import User
from app.repositories.explanation_repository import create_shap_explanation
from app.services.compliance.compliance_report import ComplianceReportGenerator


@pytest.fixture
async def sample_simulation_with_data(
    db: AsyncSession, auth_client: AsyncClient
) -> Simulation:
    """Create a sample completed simulation with full data for compliance testing."""
    from app.models.building import Building
    from app.models.enums import (
        AlgorithmType,
        BuildingType,
        ScenarioStrategy,
        SimulationScope,
        SimulationStatus,
    )
    from app.models.environment import Environment
    from app.models.scenario import Scenario
    from app.models.strategy import Strategy
    from app.models.user import User

    # Fetch the authenticated user
    user_email = getattr(auth_client, "_test_user_email", "compliance-test@example.com")
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()

    # Create environment
    env = Environment(
        name="Compliance Test Environment",
        environment_type="BUILDING",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    # Create building
    building = Building(
        environment_id=env.id,
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=150.0,
        name="Compliance Test Building",
    )
    db.add(building)
    await db.flush()

    # Create scenario
    scenario = Scenario(
        environment_id=env.id,
        name="Compliance Test Scenario",
        strategy=ScenarioStrategy.SELF_CONSUMPTION,
    )
    db.add(scenario)
    await db.flush()

    # Create strategy
    strategy = Strategy(
        name="Compliance Test Strategy",
        scenario_id=scenario.id,
        scope=SimulationScope.BUILDING,
        building_id=building.id,
        algorithm=AlgorithmType.RULE_BASED,  # Use existing enum value
        parameters={},
    )
    db.add(strategy)
    await db.flush()

    # Create simulation with sample dispatch and comprehensive KPIs
    simulation = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="SAC",
        horizon_hours=24,
        dispatch=[
            {
                "hour": 0,
                "battery_charge_kw": 2.5,
                "battery_discharge_kw": 0.0,
                "battery_soc": 0.3,
                "grid_import_kw": 3.0,
                "grid_export_kw": 0.0,
                "pv_kw": 0.0,
                "demand_kw": 0.5,
            },
            {
                "hour": 1,
                "battery_charge_kw": 0.0,
                "battery_discharge_kw": 3.0,
                "battery_soc": 0.7,
                "grid_import_kw": 0.5,
                "grid_export_kw": 0.0,
                "pv_kw": 0.0,
                "demand_kw": 3.5,
            },
        ],
        kpis={
            "total_cost_eur": 15.50,
            "total_emissions_kg": 5.2,
            "self_consumption_rate": 0.75,
            "violations": 0,
            "solve_time_s": 0.5,
            "optimality_gap_pct": 2.5,
            "extracted_rules": [
                {
                    "condition": "IF price > 0.25 AND soc > 0.8",
                    "action": "THEN discharge",
                    "confidence": 0.92,
                },
                {
                    "condition": "IF price < 0.15 AND soc < 0.3",
                    "action": "THEN charge",
                    "confidence": 0.88,
                },
            ],
            "fidelity_score": 0.90,
        },
        solve_time_s=0.5,
    )
    db.add(simulation)
    await db.flush()
    await db.commit()

    return simulation


@pytest.mark.asyncio
async def test_generate_compliance_report_basic(
    db: AsyncSession,
    sample_simulation_with_data: Simulation,
):
    """Test basic compliance report generation without optional sections."""
    generator = ComplianceReportGenerator(db)

    report = await generator.generate_report(
        simulation_id=sample_simulation_with_data.id,
        include_shap=False,
        include_rules=False,
        include_override_history=False,
    )

    # Check report structure
    assert "report_id" in report
    assert "generated_at" in report
    assert "simulation_id" in report
    assert report["simulation_id"] == sample_simulation_with_data.id

    # Check metadata section
    assert "metadata" in report
    metadata = report["metadata"]
    assert metadata["simulation_id"] == sample_simulation_with_data.id
    assert metadata["algorithm"] == "SAC"
    assert metadata["status"] == "COMPLETED"

    # Check algorithm summary
    assert "algorithm_summary" in report
    algo_summary = report["algorithm_summary"]
    assert algo_summary["algorithm_used"] == "SAC"
    assert algo_summary["algorithm_type"] == "Deep Reinforcement Learning"
    assert algo_summary["objective"] == "Minimize electricity cost"
    assert algo_summary["constraints_satisfied"] is True
    assert algo_summary["violations"] == 0
    assert algo_summary["total_cost_eur"] == 15.50

    # Check compliance checklist
    assert "compliance_checklist" in report
    checklist = report["compliance_checklist"]
    assert checklist["regulation"] == "EU AI Act (Regulation 2024/1689)"
    assert checklist["risk_category"] == "High-risk AI system"
    assert len(checklist["checks"]) == 5

    # Verify all checks are completed
    for check in checklist["checks"]:
        assert check["status"] == "completed"
        assert "requirement" in check
        assert "details" in check


@pytest.mark.asyncio
async def test_generate_compliance_report_with_shap(
    db: AsyncSession,
    sample_simulation_with_data: Simulation,
):
    """Test compliance report with SHAP summary section."""
    # Create SHAP explanation
    await create_shap_explanation(
        db=db,
        simulation_id=sample_simulation_with_data.id,
        algorithm="SAC",
        state_hash="compliance_test_hash",
        feature_importance={
            "price": 0.45,
            "soc": 0.30,
            "pv_kw": 0.15,
            "demand_kw": 0.10,
        },
        top_features=["price", "soc", "pv_kw"],
        computation_time_s=2.5,
        shap_method="DeepExplainer",
    )

    generator = ComplianceReportGenerator(db)
    report = await generator.generate_report(
        simulation_id=sample_simulation_with_data.id,
        include_shap=True,
    )

    # Check SHAP summary
    assert "shap_summary" in report
    shap_summary = report["shap_summary"]
    assert shap_summary["available"] is True
    assert len(shap_summary["top_features"]) == 4  # All 4 features
    assert shap_summary["top_features"][0]["feature"] == "price"
    assert shap_summary["top_features"][0]["importance"] == 0.45
    assert shap_summary["method"] == "DeepExplainer"
    assert "disclaimer" in shap_summary
    assert "correlation, not causation" in shap_summary["disclaimer"]


@pytest.mark.asyncio
async def test_generate_compliance_report_no_shap(
    db: AsyncSession,
    sample_simulation_with_data: Simulation,
):
    """Test compliance report when no SHAP explanation exists."""
    generator = ComplianceReportGenerator(db)
    report = await generator.generate_report(
        simulation_id=sample_simulation_with_data.id,
        include_shap=True,
    )

    # Check SHAP summary shows unavailable
    assert "shap_summary" in report
    shap_summary = report["shap_summary"]
    assert shap_summary["available"] is False
    assert "No SHAP explanations computed" in shap_summary["message"]


@pytest.mark.asyncio
async def test_generate_compliance_report_with_rules(
    db: AsyncSession,
    sample_simulation_with_data: Simulation,
):
    """Test compliance report with extracted rules section."""
    generator = ComplianceReportGenerator(db)
    report = await generator.generate_report(
        simulation_id=sample_simulation_with_data.id,
        include_rules=True,
    )

    # Check extracted rules
    assert "extracted_rules" in report
    rules = report["extracted_rules"]
    assert rules["available"] is True
    assert rules["total_rules"] == 2
    assert rules["fidelity_score"] == 0.90

    # Check rule structure
    formatted_rules = rules["rules"]
    assert len(formatted_rules) == 2
    assert formatted_rules[0]["if"] == "IF price > 0.25 AND soc > 0.8"
    assert formatted_rules[0]["then"] == "THEN discharge"
    assert formatted_rules[0]["confidence"] == 0.92


@pytest.mark.asyncio
async def test_generate_compliance_report_with_overrides(
    db: AsyncSession,
    sample_simulation_with_data: Simulation,
    auth_client: AsyncClient,
):
    """Test compliance report with human override history."""
    # Get authenticated user
    user_email = getattr(auth_client, "_test_user_email", "compliance-test@example.com")
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()

    # Create AI decision with human override
    override = AIDecision(
        simulation_id=sample_simulation_with_data.id,
        user_id=user.id,
        algorithm="SAC",
        decision_type="override",
        input_data={
            "hour": 18,
            "price": 0.35,
            "soc": 0.7,
            "original_action": "discharge",
        },
        output_decision={
            "action": "idle",
            "reason": "Grid maintenance scheduled",
        },
        human_override=True,
        override_by_user_id=user.id,
        override_reason="Operator knows grid maintenance is scheduled",
    )
    db.add(override)
    await db.commit()

    generator = ComplianceReportGenerator(db)
    report = await generator.generate_report(
        simulation_id=sample_simulation_with_data.id,
        include_override_history=True,
    )

    # Check override history
    assert "override_history" in report
    override_history = report["override_history"]
    assert override_history["available"] is True
    assert override_history["total_overrides"] == 1
    assert override_history["human_oversight_active"] is True

    # Check override details
    overrides = override_history["overrides"]
    assert len(overrides) == 1
    assert overrides[0]["action"] == "idle"
    assert (
        overrides[0]["override_reason"]
        == "Operator knows grid maintenance is scheduled"
    )
    assert overrides[0]["original_decision"] == "discharge"


@pytest.mark.asyncio
async def test_generate_compliance_report_no_overrides(
    db: AsyncSession,
    sample_simulation_with_data: Simulation,
):
    """Test compliance report when no human overrides exist."""
    generator = ComplianceReportGenerator(db)
    report = await generator.generate_report(
        simulation_id=sample_simulation_with_data.id,
        include_override_history=True,
    )

    # Check override history is available but empty (compliance system always available)
    assert "override_history" in report
    override_history = report["override_history"]
    assert override_history["available"] is True
    assert override_history["total_overrides"] == 0
    assert override_history["overrides"] == []
    assert override_history["human_oversight_active"] is False


@pytest.mark.asyncio
async def test_generate_compliance_report_simulation_not_found(
    db: AsyncSession,
):
    """Test compliance report generation with invalid simulation ID."""
    generator = ComplianceReportGenerator(db)

    with pytest.raises(ValueError, match="Simulation 99999 not found"):
        await generator.generate_report(simulation_id=99999)


@pytest.mark.asyncio
async def test_generate_compliance_report_incomplete_simulation(
    db: AsyncSession,
    auth_client: AsyncClient,
):
    """Test compliance report generation with incomplete simulation."""
    from app.models.building import Building
    from app.models.enums import (
        AlgorithmType,
        BuildingType,
        ScenarioStrategy,
        SimulationScope,
        SimulationStatus,
    )
    from app.models.environment import Environment
    from app.models.scenario import Scenario
    from app.models.strategy import Strategy
    from app.models.user import User

    # Fetch user
    user_email = getattr(auth_client, "_test_user_email", "incomplete-test@example.com")
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()

    # Create minimal FK chain
    env = Environment(
        name="Incomplete Test Environment",
        environment_type="BUILDING",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    building = Building(
        environment_id=env.id,
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=150.0,
        name="Incomplete Test Building",
    )
    db.add(building)
    await db.flush()

    scenario = Scenario(
        environment_id=env.id,
        name="Incomplete Test Scenario",
        strategy=ScenarioStrategy.SELF_CONSUMPTION,
    )
    db.add(scenario)
    await db.flush()

    strategy = Strategy(
        name="Incomplete Test Strategy",
        scenario_id=scenario.id,
        scope=SimulationScope.BUILDING,
        building_id=building.id,
        algorithm=AlgorithmType.RULE_BASED,
        parameters={},
    )
    db.add(strategy)
    await db.flush()

    # Create simulation with PENDING status
    simulation = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.PENDING,
        algorithm_used="RULE_BASED",
        horizon_hours=24,
    )
    db.add(simulation)
    await db.flush()
    await db.commit()

    generator = ComplianceReportGenerator(db)

    with pytest.raises(ValueError, match="is not complete"):
        await generator.generate_report(simulation_id=simulation.id)


@pytest.mark.asyncio
async def test_compliance_checklist_structure(
    db: AsyncSession,
    sample_simulation_with_data: Simulation,
):
    """Test EU AI Act compliance checklist has all required elements."""
    generator = ComplianceReportGenerator(db)
    report = await generator.generate_report(
        simulation_id=sample_simulation_with_data.id,
    )

    checklist = report["compliance_checklist"]

    # Check required checklist fields
    assert "regulation" in checklist
    assert "risk_category" in checklist
    assert "checks" in checklist
    assert "certification_status" in checklist
    assert "last_review_date" in checklist

    # Check all required EU AI Act articles are covered
    required_articles = [
        "Article 11",  # Technical documentation
        "Article 13",  # Transparency
        "Article 14",  # Human oversight
        "Article 15",  # Accuracy and robustness
        "Article 9",  # Risk management
    ]

    check_requirements = [check["requirement"] for check in checklist["checks"]]
    for article in required_articles:
        assert any(article in req for req in check_requirements)


@pytest.mark.asyncio
async def test_generate_full_compliance_report(
    db: AsyncSession,
    sample_simulation_with_data: Simulation,
    auth_client: AsyncClient,
):
    """Test full compliance report with all sections included."""
    # Get authenticated user
    user_email = getattr(auth_client, "_test_user_email", "compliance-test@example.com")
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()

    # Create SHAP explanation
    await create_shap_explanation(
        db=db,
        simulation_id=sample_simulation_with_data.id,
        algorithm="SAC",
        state_hash="full_compliance_test",
        feature_importance={
            "price": 0.50,
            "soc": 0.25,
            "pv_kw": 0.15,
            "demand_kw": 0.10,
        },
        top_features=["price", "soc", "pv_kw"],
        computation_time_s=3.2,
        shap_method="DeepExplainer",
    )

    # Create human override
    override = AIDecision(
        simulation_id=sample_simulation_with_data.id,
        user_id=user.id,
        algorithm="SAC",
        decision_type="override",
        input_data={"hour": 12, "price": 0.28},
        output_decision={"action": "charge"},
        human_override=True,
        override_by_user_id=user.id,
        override_reason="Testing override functionality",
    )
    db.add(override)
    await db.commit()

    # Generate full report
    generator = ComplianceReportGenerator(db)
    report = await generator.generate_report(
        simulation_id=sample_simulation_with_data.id,
        include_shap=True,
        include_rules=True,
        include_override_history=True,
    )

    # Verify all sections present
    assert "metadata" in report
    assert "algorithm_summary" in report
    assert "shap_summary" in report
    assert report["shap_summary"]["available"] is True
    assert "extracted_rules" in report
    assert report["extracted_rules"]["available"] is True
    assert "override_history" in report
    assert report["override_history"]["available"] is True
    assert "compliance_checklist" in report

    # Verify report ID format
    assert report["report_id"].startswith("compliance-")
    assert str(sample_simulation_with_data.id) in report["report_id"]
