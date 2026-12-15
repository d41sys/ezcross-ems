"""Unit tests for DistrictPlanningService orchestration, baseline deltas, and validation."""

from __future__ import annotations

import math
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.schemas.district_planning import (
    LecEnergySharingStudyRequest,
    LecMemberProfileInput,
    MicrogridResilienceStudyRequest,
    OutageSimulationInput,
    OutageSweepInput,
    ProjectFinanceStudyRequest,
    ReserveAssessmentInput,
    ReserveAssetInput,
    ResilienceBessConfig,
    ResilienceGeneratorConfig,
)
from app.services.district_planning_service import (
    DistrictPlanningNotFoundError,
    DistrictPlanningService,
    DistrictPlanningValidationError,
)


def _mock_empty_db() -> AsyncMock:
    db = AsyncMock()
    empty_result = SimpleNamespace(scalar_one_or_none=lambda: None)
    db.execute = AsyncMock(return_value=empty_result)
    return db


class TestProjectFinanceService:
    @pytest.mark.asyncio
    async def test_separated_streams_compute_no_faas_baseline_delta_and_o1_target(
        self,
    ) -> None:
        service = DistrictPlanningService()
        request = ProjectFinanceStudyRequest(
            capex_eur=400_000.0,
            annual_opex_eur=12_000.0,
            lifetime_years=15,
            discount_rate=0.06,
            energy_savings_eur=48_000.0,
            faas_revenue_eur=18_000.0,
            degradation_rate=0.005,
            escalation_rate=0.02,
            debt_ratio=0.65,
            interest_rate=0.045,
            tenor_years=10,
            grace_years=1,
            min_dscr_covenant=1.20,
            annual_energy_kwh=450_000.0,
        )
        res = await service.evaluate_project_finance_study(
            _mock_empty_db(), user_id=1, request=request
        )

        assert res.data_source == "user_supplied"
        assert res.revenue_streams.streams_separated is True
        assert res.revenue_streams.energy_savings_eur == 48_000.0
        assert res.revenue_streams.faas_revenue_eur == 18_000.0
        assert math.isclose(res.revenue_streams.annual_revenue_eur, 66_000.0)
        assert res.reconciliation["all_checks_passed"] is True
        assert res.debt is not None
        assert res.debt["principal_reconciled"] is True
        assert res.lcoe_and_sensitivity["lcoe_eur_per_mwh"] is not None
        assert len(res.lcoe_and_sensitivity["tornado"]) == 5

        # Explicit no-FaaS baseline delta
        delta = res.baseline_delta
        assert delta.baseline_label == "no_faas_energy_savings_only"
        assert delta.npv_delta_eur > 0.0
        assert delta.payback_delta_years is not None and delta.payback_delta_years < 0.0
        assert delta.payback_delta_pct is not None and delta.payback_delta_pct <= -10.0
        assert delta.o1_payback_target_met is True
        assert delta.irr_delta is not None and delta.irr_delta > 0.0

    @pytest.mark.asyncio
    async def test_custom_baseline_override_and_sample_preset_flag(self) -> None:
        service = DistrictPlanningService()
        request = ProjectFinanceStudyRequest(
            is_sample_preset=True,
            capex_eur=250_000.0,
            annual_opex_eur=8_000.0,
            lifetime_years=12,
            discount_rate=0.05,
            energy_savings_eur=40_000.0,
            faas_revenue_eur=5_000.0,
            baseline_capex_eur=230_000.0,
            baseline_annual_opex_eur=7_500.0,
            baseline_energy_savings_eur=30_000.0,
        )
        res = await service.evaluate_project_finance_study(
            _mock_empty_db(), user_id=1, request=request
        )

        assert res.data_source == "sample_preset"
        assert res.baseline_delta.baseline_label == "custom_baseline"
        assert res.baseline_delta.npv_delta_eur > 0.0

    @pytest.mark.asyncio
    async def test_bundled_revenue_sets_streams_separated_false_and_adds_note(
        self,
    ) -> None:
        service = DistrictPlanningService()
        request = ProjectFinanceStudyRequest(
            capex_eur=100_000.0,
            annual_opex_eur=4_000.0,
            lifetime_years=10,
            discount_rate=0.05,
            annual_revenue_eur=22_000.0,
        )
        res = await service.evaluate_project_finance_study(
            _mock_empty_db(), user_id=1, request=request
        )

        assert res.revenue_streams.streams_separated is False
        assert (
            res.baseline_delta.baseline_label == "bundled_revenue_no_separate_baseline"
        )
        assert math.isclose(res.baseline_delta.npv_delta_eur, 0.0, abs_tol=1e-9)
        assert any("ADR 0003" in note for note in res.hydration_notes)

    def test_schema_rejects_conflicting_revenue_fields_and_missing_interest_rate(
        self,
    ) -> None:
        with pytest.raises(ValidationError):
            ProjectFinanceStudyRequest(
                capex_eur=100_000.0,
                annual_opex_eur=5_000.0,
                lifetime_years=10,
                discount_rate=0.05,
                annual_revenue_eur=20_000.0,
                energy_savings_eur=15_000.0,
            )

        with pytest.raises(ValidationError):
            ProjectFinanceStudyRequest(
                capex_eur=100_000.0,
                annual_opex_eur=5_000.0,
                lifetime_years=10,
                discount_rate=0.05,
                energy_savings_eur=20_000.0,
                debt_ratio=0.7,
            )

    @pytest.mark.asyncio
    async def test_unknown_environment_raises_not_found(self) -> None:
        service = DistrictPlanningService()
        request = ProjectFinanceStudyRequest(
            environment_id=999,
            capex_eur=100_000.0,
            annual_opex_eur=5_000.0,
            lifetime_years=10,
            discount_rate=0.05,
            energy_savings_eur=20_000.0,
        )
        with pytest.raises(DistrictPlanningNotFoundError):
            await service.evaluate_project_finance_study(
                _mock_empty_db(), user_id=1, request=request
            )


class TestMicrogridResilienceService:
    @pytest.mark.asyncio
    async def test_resilience_evaluates_baseline_delta_and_consistent_dispatch_trace(
        self,
    ) -> None:
        service = DistrictPlanningService()
        critical_load = [40.0, 45.0, 50.0, 60.0, 55.0, 45.0, 40.0, 35.0]
        pv_profile = [0.0, 5.0, 20.0, 45.0, 55.0, 35.0, 10.0, 0.0]

        request = MicrogridResilienceStudyRequest(
            outage=OutageSimulationInput(
                critical_load_kw=critical_load,
                pv_available_kw=pv_profile,
                include_timeseries=True,
            ),
            reserve=ReserveAssessmentInput(
                assets=[
                    ReserveAssetInput(
                        asset_id="bess-1",
                        kind="bess",
                        available_kw=100.0,
                        grid_forming=True,
                    ),
                    ReserveAssetInput(
                        asset_id="chp-1",
                        kind="chp",
                        available_kw=90.0,
                        grid_forming=True,
                    ),
                    ReserveAssetInput(
                        asset_id="pv-1",
                        kind="pv",
                        available_kw=60.0,
                        grid_forming=False,
                    ),
                ],
                critical_load_kw=60.0,
                pv_cloud_ramp_drop_kw=15.0,
                min_spinning_reserve_pct=10.0,
                min_grid_forming_units=1,
            ),
            sweep=OutageSweepInput(
                critical_load_kw=critical_load,
                pv_available_kw=pv_profile,
                outage_duration_hours=4.0,
                stride=1,
                wrap_around=True,
            ),
            bess=ResilienceBessConfig(
                capacity_kwh=250.0,
                initial_soc=0.75,
                min_soc=0.10,
                max_soc=0.95,
                max_charge_kw=100.0,
                max_discharge_kw=100.0,
            ),
            generator=ResilienceGeneratorConfig(
                rated_kw=90.0,
                min_load_kw=15.0,
                fuel_reserve_kwh_e=400.0,
            ),
            voll_eur_per_kwh=12.0,
            dt_hours=1.0,
        )

        res = await service.evaluate_microgrid_resilience_study(
            _mock_empty_db(), user_id=1, request=request
        )

        assert res.verdict == "RESILIENT"
        assert res.audit["energy_balance_closed"] is True
        assert res.audit["bess_balance_closed"] is True
        assert res.audit["fuel_balance_closed"] is True
        assert res.sweep is not None
        assert res.sweep["survival_probability_pct"] == 100.0

        # Baseline delta against zero-backup grid-only outage
        delta = res.baseline_delta
        assert delta.baseline_label == "no_backup_grid_only"
        assert delta.baseline_hours_survived == 0.0
        assert delta.hours_survived_delta == 8.0
        assert math.isclose(delta.critical_load_served_pct_delta, 100.0)
        assert math.isclose(delta.unserved_energy_avoided_kwh, math.fsum(critical_load))
        assert math.isclose(delta.voll_avoided_eur, math.fsum(critical_load) * 12.0)

        # Dispatch trace matches engine totals exactly
        assert res.dispatch_trace is not None
        assert math.isclose(
            math.fsum(res.dispatch_trace.pv_to_load_kw),
            res.outage["pv_to_load_kwh"],
            rel_tol=1e-9,
        )
        assert math.isclose(
            math.fsum(res.dispatch_trace.bess_discharge_kw),
            res.outage["bess_discharged_kwh"],
            rel_tol=1e-9,
        )
        assert math.isclose(
            math.fsum(res.dispatch_trace.generator_to_load_kw),
            res.outage["generator_to_load_kwh"],
            rel_tol=1e-9,
        )
        assert math.isclose(
            math.fsum(res.dispatch_trace.unserved_kw),
            res.outage["unserved_energy_kwh"],
            rel_tol=1e-9,
        )

    @pytest.mark.asyncio
    async def test_missing_reserve_without_environment_raises_validation_error(
        self,
    ) -> None:
        service = DistrictPlanningService()
        request = MicrogridResilienceStudyRequest(
            outage=OutageSimulationInput(critical_load_kw=[10.0, 10.0]),
        )
        with pytest.raises(
            DistrictPlanningValidationError, match="reserve is required"
        ):
            await service.evaluate_microgrid_resilience_study(
                _mock_empty_db(), user_id=1, request=request
            )


class TestLecEnergySharingService:
    @pytest.mark.asyncio
    async def test_dynamic_proportional_settlement_shapley_and_baseline_delta(
        self,
    ) -> None:
        service = DistrictPlanningService()
        request = LecEnergySharingStudyRequest(
            members=[
                LecMemberProfileInput(
                    member_id="residential-1",
                    demand_kwh=[4.0, 3.0, 2.0, 5.0],
                    generation_kwh=[0.0, 8.0, 10.0, 1.0],
                    priority_tier=1,
                ),
                LecMemberProfileInput(
                    member_id="office-1",
                    demand_kwh=[2.0, 7.0, 9.0, 3.0],
                    generation_kwh=[0.0, 1.0, 2.0, 0.0],
                    priority_tier=2,
                ),
                LecMemberProfileInput(
                    member_id="school-1",
                    demand_kwh=[1.0, 5.0, 6.0, 2.0],
                    generation_kwh=[0.0, 4.0, 5.0, 0.0],
                    priority_tier=1,
                ),
            ],
            community_generation_kwh=[0.0, 6.0, 8.0, 0.0],
            key_type="dynamic_proportional",
            retail_import_eur_per_kwh=0.30,
            feed_in_eur_per_kwh=0.08,
            local_grid_fee_discount_eur_per_kwh=0.02,
            include_shapley=True,
        )

        res = await service.evaluate_lec_energy_sharing_study(
            _mock_empty_db(), user_id=1, request=request
        )

        assert res.key_type == "dynamic_proportional"
        assert res.horizon_steps == 4
        assert res.conservation_receipt["all_conservation_checks_passed"] is True
        assert res.conservation_receipt["individually_rational"] is True
        assert res.shapley is not None
        assert res.shapley["method"] == "exact"
        assert res.shapley["axioms"]["efficiency_satisfied"] is True

        delta = res.baseline_delta
        assert delta.baseline_label == "standalone_individual_billing"
        assert delta.community_savings_eur > 0.0
        assert delta.community_total_bill_eur < delta.standalone_total_bill_eur
        assert delta.grid_import_reduction_kwh > 0.0
        assert delta.individually_rational is True

    @pytest.mark.asyncio
    async def test_missing_members_and_environment_raises_validation_error(
        self,
    ) -> None:
        service = DistrictPlanningService()
        request = LecEnergySharingStudyRequest(
            retail_import_eur_per_kwh=0.30,
            feed_in_eur_per_kwh=0.08,
        )
        with pytest.raises(DistrictPlanningValidationError):
            await service.evaluate_lec_energy_sharing_study(
                _mock_empty_db(), user_id=1, request=request
            )
