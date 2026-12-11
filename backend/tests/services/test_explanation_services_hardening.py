"""Standalone hardening unit tests for explanation services and providers (Issue #399)."""

from __future__ import annotations

import logging
import math
import os
import secrets
import sys
import types
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
import pytest

# Ensure Settings can initialize cleanly when running with --noconftest
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://localhost:5432/digires_test"
)
os.environ.setdefault("SECRET_KEY", secrets.token_hex(32))

from app.services.cache_service import CacheService
from app.services.explanation.explanation_service import (
    ExplanationService as CanonicalExplanationService,
)
from app.services.explanation.templates import (
    ExplanationContext,
    ExplanationTemplate,
    generate_explanation,
    select_template,
)
from app.services.explanation_service import ExplanationService
from app.services.explanations.providers.learned_control import (
    LearnedControlConfig,
    compute_learned_control_evidence,
)
from app.services.explanations.providers.optimization_native import (
    OptimizationEvidenceConfig,
    compute_optimization_evidence,
)
from app.services.explanations.providers.temporal_perturbation import (
    TemporalPerturbationConfig,
    compute_temporal_perturbation,
)
from app.services.explanations.providers.time_shap import (
    TimeSHAPConfig,
    compute_time_shap,
)
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    KPIs,
    ProblemInputs,
    Solution,
    TariffSchedule,
)
from app.services.shap_explainer import HourlyShapExplanation, ShapExplainerService


def _make_context(**overrides: Any) -> ExplanationContext:
    base: dict[str, Any] = {
        "hour": 12,
        "price": 0.25,
        "soc": 0.5,
        "action": "idle",
        "power_kw": 0.0,
        "cost_impact": 0.0,
        "demand_kw": 3.0,
        "pv_kw": 2.0,
        "grid_import_kw": 1.0,
        "grid_export_kw": 0.0,
    }
    base.update(overrides)
    return ExplanationContext(**base)


def _make_problem_inputs(**overrides: Any) -> ProblemInputs:
    base: dict[str, Any] = {
        "environment_id": 1,
        "horizon_hours": 4,
        "pv_forecast_p50": [0.0, 2.0, 4.0, 1.0],
        "demand_forecast": [2.0, 3.0, 2.5, 4.0],
        "assets": [],
        "tariffs": TariffSchedule(
            import_prices=[0.15, 0.20, 0.35, 0.25],
            export_prices=[0.05, 0.05, 0.08, 0.05],
        ),
    }
    base.update(overrides)
    return ProblemInputs(**base)


def _make_solution(horizon: int = 4, soc: float = 5.0) -> Solution:
    dispatch = [
        HourlyDispatch(
            hour=h,
            pv_kw=2.0,
            battery_charge_kw=0.0,
            battery_discharge_kw=0.0,
            grid_import_kw=1.0,
            grid_export_kw=0.0,
            battery_soc=soc,
        )
        for h in range(horizon)
    ]
    return Solution(
        algorithm="sac",
        status="optimal",
        dispatch=dispatch,
        kpis=KPIs(
            total_cost_eur=10.0,
            grid_import_kwh=4.0,
            grid_export_kwh=0.0,
            self_consumption_pct=50.0,
            self_sufficiency_pct=50.0,
            peak_import_kw=1.0,
        ),
        solve_time_s=0.1,
    )


# ---------------------------------------------------------------------------
# 1. Re-export compatibility
# ---------------------------------------------------------------------------


def test_explanation_service_reexport_identity() -> None:
    assert ExplanationService is CanonicalExplanationService


# ---------------------------------------------------------------------------
# 2. Templates hardening
# ---------------------------------------------------------------------------


class TestTemplatesHardening:
    def test_detailed_zero_demand_with_pv_avoids_zero_division(self) -> None:
        ctx = _make_context(demand_kw=0.0, pv_kw=4.5, grid_export_kw=4.5)
        text = ExplanationTemplate.generate(ctx, level="detailed")
        assert "4.5kW" in text
        assert "no active demand" in text.lower()

    def test_technical_level_accepted_and_invalid_level_rejected(self) -> None:
        ctx = _make_context(action="discharge", power_kw=3.0, price=0.40)
        assert "discharged" in ExplanationTemplate.generate(ctx, level="technical")
        with pytest.raises(ValueError, match="Invalid explanation level"):
            ExplanationTemplate.generate(ctx, level="verbose")

    @pytest.mark.parametrize(
        ("field", "bad_value"),
        [
            ("hour", -1),
            ("hour", True),
            ("price", float("nan")),
            ("price", float("inf")),
            ("price", True),
            ("soc", float("-inf")),
            ("soc", False),
            ("power_kw", float("nan")),
            ("cost_impact", float("inf")),
            ("demand_kw", float("nan")),
            ("pv_kw", float("inf")),
            ("grid_import_kw", float("nan")),
            ("grid_export_kw", float("inf")),
            ("temperature_c", float("nan")),
            ("action", "   "),
            ("ev_charging", 1),
        ],
    )
    def test_context_rejects_invalid_values(self, field: str, bad_value: Any) -> None:
        with pytest.raises(ValueError):
            _make_context(**{field: bad_value})

    def test_post_mutation_non_finite_rejected_before_rendering(self) -> None:
        ctx = _make_context()
        ctx.price = float("nan")
        with pytest.raises(ValueError, match="price must be finite"):
            ExplanationTemplate.generate(ctx, level="simple")
        with pytest.raises(ValueError, match="price must be finite"):
            ExplanationTemplate.match_template(ctx)

    def test_mapping_helpers_reject_non_finite_and_bool(self) -> None:
        assert select_template({"action": "charge", "power": 2.0}) == "battery_charge"
        assert "charged" in generate_explanation(
            {"hour": 3, "action": "charge", "power_kw": 2.0, "price": 0.10}
        )

        with pytest.raises(ValueError, match="bool"):
            select_template({"hour": True})
        with pytest.raises(ValueError, match="finite"):
            generate_explanation({"price": float("nan")})
        with pytest.raises(ValueError, match="bool"):
            generate_explanation({"soc": True})
        with pytest.raises(ValueError, match="finite"):
            generate_explanation({"demand": "inf"})


# ---------------------------------------------------------------------------
# 3. ExplanationService hardening
# ---------------------------------------------------------------------------


class TestExplanationServiceHardening:
    @pytest.mark.asyncio
    async def test_explain_hour_happy_path_and_context_copy(self) -> None:
        sim = SimpleNamespace(
            id=7,
            status=SimpleNamespace(value="COMPLETED"),
            dispatch=[
                {
                    "pv_kw": 1.0,
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 4.0,
                    "grid_import_kw": 0.0,
                    "grid_export_kw": 0.0,
                    "battery_soc": 0.65,
                }
            ],
            kpis={"total_cost": 5.0},
            forecast_data={"tariffs": {"import_prices": [0.38]}, "demand": [5.0]},
        )
        service = ExplanationService(Mock())
        with patch(
            "app.services.explanation.explanation_service.get_simulation",
            new=AsyncMock(return_value=sim),
        ):
            res = await service.explain_hour(7, hour=0, level="detailed")
        assert res["used_fallback"] is False
        assert res["template_used"] == "battery_discharge"
        assert isinstance(res["context"], dict)
        assert res["context"]["price"] == pytest.approx(0.38)

    @pytest.mark.asyncio
    async def test_explain_hour_rejects_invalid_inputs(self) -> None:
        service = ExplanationService(Mock())
        with pytest.raises(ValueError, match="hour must be non-negative"):
            await service.explain_hour(1, hour=-1)
        with pytest.raises(ValueError, match="hour must be an integer"):
            await service.explain_hour(1, hour=True)
        with pytest.raises(ValueError, match="Invalid explanation level"):
            await service.explain_hour(1, hour=0, level="unknown")

    @pytest.mark.asyncio
    async def test_explain_hour_narrow_fallback_does_not_swallow_unexpected_errors(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        sim = SimpleNamespace(
            id=9,
            status="COMPLETED",
            dispatch=[{"pv_kw": 1.0, "grid_import_kw": 1.0, "battery_soc": 0.5}],
            kpis={"total_cost": 1.0},
            forecast_data={"tariffs": {"import_prices": [0.25]}, "demand": [2.0]},
        )
        shap_rec = SimpleNamespace(
            top_features=["price", "soc"],
            feature_importance={"price": float("nan"), "soc": 0.4},
        )
        service = ExplanationService(Mock())

        # Expected ValueError in template triggers SHAP fallback and sanitizes NaN importance
        with (
            patch(
                "app.services.explanation.explanation_service.get_simulation",
                new=AsyncMock(return_value=sim),
            ),
            patch(
                "app.services.explanation.explanation_service.get_latest_shap_explanation",
                new=AsyncMock(return_value=shap_rec),
            ),
            patch.object(
                ExplanationTemplate,
                "generate",
                side_effect=ValueError("bad template input"),
            ),
            caplog.at_level(logging.WARNING),
        ):
            fallback = await service.explain_hour(9, hour=0, level="simple")

        assert fallback["used_fallback"] is True
        assert fallback["shap_top_features"] == ["price", "soc"]
        assert "nan" not in fallback["explanation"].lower()
        assert "0.0% importance" in fallback["explanation"]
        assert "40.0% importance" in fallback["explanation"]

        # Unexpected RuntimeError must NOT be silently swallowed
        with (
            patch(
                "app.services.explanation.explanation_service.get_simulation",
                new=AsyncMock(return_value=sim),
            ),
            patch.object(
                ExplanationTemplate,
                "generate",
                side_effect=RuntimeError("unexpected internal crash"),
            ),
        ):
            with pytest.raises(RuntimeError, match="unexpected internal crash"):
                await service.explain_hour(9, hour=0, level="simple")

    @pytest.mark.asyncio
    async def test_fallback_handles_empty_top_features(self) -> None:
        shap_rec = SimpleNamespace(top_features=[], feature_importance=None)
        service = ExplanationService(Mock())
        with patch(
            "app.services.explanation.explanation_service.get_latest_shap_explanation",
            new=AsyncMock(return_value=shap_rec),
        ):
            res = await service._fallback_to_shap(1, hour=5)
        assert res["used_fallback"] is True
        assert "No detailed explanation available" in res["explanation"]

    def test_build_context_rejects_negative_hour_and_non_finite_dispatch(self) -> None:
        service = ExplanationService(Mock())
        sim = SimpleNamespace(
            id=1,
            dispatch=[{"pv_kw": float("nan")}],
            forecast_data={},
        )
        with pytest.raises(ValueError, match="hour must be non-negative"):
            service._build_context(sim, -1)
        with pytest.raises(ValueError, match="pv_kw must be finite"):
            service._build_context(sim, 0)

    def test_build_context_handles_none_values_safely(self) -> None:
        service = ExplanationService(Mock())
        sim = SimpleNamespace(
            id=1,
            dispatch=[
                {
                    "pv_kw": None,
                    "battery_charge_kw": None,
                    "battery_discharge_kw": None,
                    "grid_import_kw": 2.0,
                    "grid_export_kw": None,
                    "battery_soc": None,
                }
            ],
            forecast_data=None,
        )
        ctx = service._build_context(sim, 0)
        # No stored demand series: recovered from the hour's energy balance.
        assert ctx.demand_kw == 2.0
        assert ctx.pv_kw == 0.0
        assert ctx.soc is None

        # District/network rows carry demand_kw; with PV curtailed it differs
        # from the energy balance (here 3 kW PV + 1 kW import = 4 kW), and
        # the stored demand wins.
        district = SimpleNamespace(
            id=2,
            dispatch=[
                {
                    "pv_kw": 3.0,
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 0.0,
                    "grid_import_kw": 1.0,
                    "grid_export_kw": 0.0,
                    "battery_soc": 0.0,
                    "demand_kw": 2.5,
                }
            ],
            forecast_data=None,
        )
        assert service._build_context(district, 0).demand_kw == 2.5

    def test_recommend_algorithm_validation(self) -> None:
        assert (
            ExplanationService.recommend_algorithm(0, False)["algorithm"]
            == "rule_based"
        )
        with pytest.raises(ValueError, match="num_assets"):
            ExplanationService.recommend_algorithm(-1, False)
        with pytest.raises(ValueError, match="num_assets"):
            ExplanationService.recommend_algorithm(True, False)
        with pytest.raises(ValueError, match="battery_capacity_kwh"):
            ExplanationService.recommend_algorithm(
                1, True, battery_capacity_kwh=float("nan")
            )
        with pytest.raises(ValueError, match="horizon_hours"):
            ExplanationService.recommend_algorithm(1, True, horizon_hours=0)

    def test_explain_hour_static_and_simulation_hardening(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with pytest.raises(ValueError, match="hour must be non-negative"):
            ExplanationService.explain_hour_static(-1, {}, [0.2])
        with pytest.raises(ValueError, match="prices must be finite"):
            ExplanationService.explain_hour_static(0, {}, [float("inf")])
        with pytest.raises(ValueError, match="bool"):
            ExplanationService.explain_hour_static(0, {"pv_kw": True}, [0.2])

        schedule = [
            {"battery_discharge_kw": 2.0, "battery_soc": 0.6, "demand_kw": 2.0},
            {"battery_discharge_kw": float("nan")},
            {"grid_import_kw": 1.5, "demand_kw": 1.5},
        ]
        with caplog.at_level(logging.WARNING):
            results = ExplanationService.explain_simulation(
                schedule, [0.35, 0.25, 0.20]
            )
        assert len(results) == 2
        assert [r["hour"] for r in results] == [0, 2]
        assert any("Skipping hour=1" in rec.message for rec in caplog.records)


# ---------------------------------------------------------------------------
# 4. Learned Control Provider hardening
# ---------------------------------------------------------------------------


class TestLearnedControlHardening:
    def test_happy_path_and_no_shared_mutable_state(self) -> None:
        trajectory = {
            "states": [[0.5, 2.0], [0.6, 1.5], [0.7, 1.0]],  # T+1 terminal state
            "actions": [[1.0], [-0.5]],
            "rewards": [-0.2, 0.4],
            "reward_components": {"cost": -0.2, "comfort": [0.1, 0.3]},
        }
        blocks = compute_learned_control_evidence(
            trajectory, LearnedControlConfig(target="net_cost")
        )
        assert len(blocks) == 2
        assert blocks[0].inline_payload is not None
        assert blocks[1].inline_payload is not None

        # Mutate inputs and verify output payloads are isolated
        trajectory["rewards"].append(999.0)
        trajectory["states"][0][0] = -99.0
        trajectory["reward_components"]["cost"] = 999.0
        assert blocks[0].inline_payload["rewards"] == [-0.2, 0.4]
        assert blocks[0].inline_payload["states"][0][0] == 0.5
        assert blocks[1].inline_payload["components"]["cost"] == -0.2

    def test_empty_trajectory_allowed(self) -> None:
        blocks = compute_learned_control_evidence(
            {}, LearnedControlConfig(target="cost")
        )
        assert blocks[0].inline_payload == {"states": [], "actions": [], "rewards": []}
        assert blocks[1].inline_payload == {"components": {}}

    def test_rejects_mismatched_lengths_and_non_finite_values(self) -> None:
        cfg = LearnedControlConfig(target="cost")
        with pytest.raises(ValueError, match="length mismatch"):
            compute_learned_control_evidence(
                {"actions": [1.0, 2.0], "rewards": [0.1]}, cfg
            )
        with pytest.raises(ValueError, match="length mismatch"):
            compute_learned_control_evidence(
                {"states": [1.0, 2.0, 3.0, 4.0], "actions": [1.0], "rewards": [0.5]},
                cfg,
            )
        with pytest.raises(ValueError, match="finite"):
            compute_learned_control_evidence({"rewards": [0.1, float("nan")]}, cfg)
        with pytest.raises(ValueError, match="finite"):
            compute_learned_control_evidence({"rewards": [True]}, cfg)
        with pytest.raises(ValueError, match="non-finite"):
            compute_learned_control_evidence({"states": [[1.0, float("inf")]]}, cfg)
        with pytest.raises(ValueError, match="finite"):
            compute_learned_control_evidence(
                {"reward_components": {"cost": float("-inf")}}, cfg
            )
        with pytest.raises(ValueError, match="target"):
            LearnedControlConfig(target="   ")


# ---------------------------------------------------------------------------
# 5. Optimization Native Provider hardening
# ---------------------------------------------------------------------------


class TestOptimizationNativeHardening:
    def test_happy_path_and_reconciliation_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        solver_result = {
            "objective_components": {"energy": 10.0, "peak": 2.5},
            "objective_value": 12.0,
            "constraints": [
                {"name": "soc_max", "status": "binding", "slack": 0.0},
                {"name": "grid_limit", "status": "slack", "slack": 3.2},
            ],
        }
        with caplog.at_level(logging.WARNING):
            blocks = compute_optimization_evidence(
                solver_result,
                OptimizationEvidenceConfig(
                    target="total_cost", objective_value=12.0, tolerance=0.01
                ),
            )
        assert len(blocks) == 2
        obj_payload = blocks[0].inline_payload
        assert obj_payload is not None
        assert obj_payload["recomputed_total"] == pytest.approx(12.5)
        assert any("drift exceeds tolerance" in r.message for r in caplog.records)

        # Input isolation check
        solver_result["objective_components"]["energy"] = -1.0
        assert obj_payload["components"]["energy"] == 10.0

    def test_empty_components_omits_recomputed_total(self) -> None:
        blocks = compute_optimization_evidence(
            {"objective_components": {}, "objective_value": 0.0, "constraints": []},
            OptimizationEvidenceConfig(target="cost", objective_value=0.0),
        )
        assert blocks[0].inline_payload == {"components": {}, "total": 0.0}
        assert blocks[1].inline_payload == {"constraints": []}

    def test_rejects_non_finite_bool_and_malformed_inputs(self) -> None:
        with pytest.raises(ValueError, match="target"):
            OptimizationEvidenceConfig(target="", objective_value=1.0)
        with pytest.raises(ValueError, match="finite"):
            OptimizationEvidenceConfig(target="c", objective_value=float("nan"))
        with pytest.raises(ValueError, match="non-negative"):
            OptimizationEvidenceConfig(target="c", objective_value=1.0, tolerance=-0.1)

        cfg = OptimizationEvidenceConfig(target="c", objective_value=1.0)
        with pytest.raises(ValueError, match="finite"):
            compute_optimization_evidence(
                {"objective_components": {"a": float("inf")}, "objective_value": 1.0},
                cfg,
            )
        with pytest.raises(ValueError, match="finite"):
            compute_optimization_evidence(
                {"objective_components": {"a": True}, "objective_value": 1.0}, cfg
            )
        with pytest.raises(ValueError, match="slack"):
            compute_optimization_evidence(
                {"constraints": [{"name": "c1", "slack": float("nan")}]}, cfg
            )
        with pytest.raises(ValueError, match="mapping"):
            compute_optimization_evidence({"constraints": ["not-a-dict"]}, cfg)


# ---------------------------------------------------------------------------
# 6. Temporal Perturbation Provider hardening
# ---------------------------------------------------------------------------


class TestTemporalPerturbationHardening:
    def test_deterministic_mean_attribution_and_no_input_mutation(self) -> None:
        def model(feats: dict[str, list[float]]) -> list[float]:
            # Intentionally mutate input to verify provider isolates caller baseline
            val = sum(feats["temp"]) * 2.0 + sum(feats["solar"]) * 0.5
            feats["temp"][0] = -9999.0
            return [val]

        baseline = {"temp": [10.0, 20.0], "solar": [4.0, 6.0]}
        cfg = TemporalPerturbationConfig(
            target="load_kw",
            features=["temp", "solar"],
            mask_strategy="zero",
            seed=123,
            sample_count=40,
        )
        blocks_a = compute_temporal_perturbation(model, baseline, cfg)
        blocks_b = compute_temporal_perturbation(model, baseline, cfg)

        # Caller baseline untouched
        assert baseline == {"temp": [10.0, 20.0], "solar": [4.0, 6.0]}
        # Deterministic across runs
        assert blocks_a[0].inline_payload == blocks_b[0].inline_payload
        assert blocks_a[1].inline_payload == blocks_b[1].inline_payload

        # Mean delta per (timestep, feature) for zeroing temp[0]=10.0 is exactly 20.0
        ts = blocks_a[1].inline_payload["timesteps"]
        assert ts[0][0] == pytest.approx(20.0)
        assert ts[1][0] == pytest.approx(40.0)
        assert ts[0][1] == pytest.approx(2.0)
        assert ts[1][1] == pytest.approx(3.0)

    def test_mean_and_median_mask_on_constant_zero_variance_series(self) -> None:
        baseline = {"const": [5.0, 5.0, 5.0]}
        for strategy in ("mean", "median"):
            cfg = TemporalPerturbationConfig(
                target="load_kw",
                features=["const"],
                mask_strategy=strategy,
                seed=7,
                sample_count=10,
            )
            blocks = compute_temporal_perturbation(
                lambda x: [sum(x["const"])], baseline, cfg
            )
            assert blocks[0].inline_payload["features"] == [
                {"feature": "const", "importance": 0.0}
            ]
            assert all(
                all(math.isfinite(v) and v == 0.0 for v in row)
                for row in blocks[1].inline_payload["timesteps"]
            )

    def test_empty_series_handled_cleanly_without_index_error(self) -> None:
        called = False

        def should_not_run(_: dict[str, list[float]]) -> list[float]:
            nonlocal called
            called = True
            return [0.0]

        cfg = TemporalPerturbationConfig(
            target="load_kw", features=["a", "b"], sample_count=10
        )
        blocks = compute_temporal_perturbation(should_not_run, {"a": [], "b": []}, cfg)
        assert called is False
        assert blocks[0].inline_payload["features"] == [
            {"feature": "a", "importance": 0.0},
            {"feature": "b", "importance": 0.0},
        ]
        assert blocks[1].inline_payload["timesteps"] == []

    def test_rejects_invalid_config_mismatched_and_non_finite_inputs(self) -> None:
        with pytest.raises(ValueError, match="features must not be empty"):
            TemporalPerturbationConfig(target="y", features=[])
        with pytest.raises(ValueError, match="duplicate feature"):
            TemporalPerturbationConfig(target="y", features=["a", "a"])
        with pytest.raises(ValueError, match="Unsupported mask_strategy"):
            TemporalPerturbationConfig(target="y", features=["a"], mask_strategy="drop")
        with pytest.raises(ValueError, match="sample_count must be positive"):
            TemporalPerturbationConfig(target="y", features=["a"], sample_count=0)
        with pytest.raises(ValueError, match="sample_count must be an integer"):
            TemporalPerturbationConfig(target="y", features=["a"], sample_count=True)

        cfg = TemporalPerturbationConfig(
            target="y", features=["a", "b"], sample_count=5
        )
        with pytest.raises(ValueError, match="missing required features"):
            compute_temporal_perturbation(lambda x: [1.0], {"a": [1.0]}, cfg)
        with pytest.raises(ValueError, match="Mismatched feature series lengths"):
            compute_temporal_perturbation(
                lambda x: [1.0], {"a": [1.0, 2.0], "b": [1.0]}, cfg
            )
        with pytest.raises(ValueError, match="finite"):
            compute_temporal_perturbation(
                lambda x: [1.0], {"a": [float("nan")], "b": [1.0]}, cfg
            )
        with pytest.raises(ValueError, match="non-finite"):
            compute_temporal_perturbation(
                lambda x: [float("inf")], {"a": [1.0], "b": [1.0]}, cfg
            )
        with pytest.raises(ValueError, match="must not be empty"):
            compute_temporal_perturbation(lambda x: [], {"a": [1.0], "b": [1.0]}, cfg)


# ---------------------------------------------------------------------------
# 7. TimeSHAP Provider hardening
# ---------------------------------------------------------------------------


class TestTimeSHAPHardening:
    def test_returns_none_when_adapter_unsupported_or_package_missing(self) -> None:
        cfg = TimeSHAPConfig(target="load_kw", features=["temp"])
        assert (
            compute_time_shap(
                object(),
                {"temp": [10.0, 12.0]},
                cfg,
                adapter_supports_masking=False,
            )
            is None
        )
        with patch.dict(sys.modules, {"timeshap": None}):
            assert (
                compute_time_shap(
                    object(),
                    {"temp": [10.0, 12.0]},
                    cfg,
                    adapter_supports_masking=True,
                )
                is None
            )

    def test_returns_empty_list_when_timeshap_installed(self) -> None:
        cfg = TimeSHAPConfig(target="load_kw", features=["temp"])
        fake_mod = types.ModuleType("timeshap")
        with patch.dict(sys.modules, {"timeshap": fake_mod}):
            res = compute_time_shap(
                object(), {"temp": [10.0, 12.0]}, cfg, adapter_supports_masking=True
            )
        assert res == []

    def test_rejects_invalid_config_and_background(self) -> None:
        with pytest.raises(ValueError, match="target"):
            TimeSHAPConfig(target="", features=["a"])
        with pytest.raises(ValueError, match="features must not be empty"):
            TimeSHAPConfig(target="y", features=[])
        with pytest.raises(ValueError, match="n_samples must be positive"):
            TimeSHAPConfig(target="y", features=["a"], n_samples=0)
        with pytest.raises(ValueError, match="seed must be an integer"):
            TimeSHAPConfig(target="y", features=["a"], seed=True)

        cfg = TimeSHAPConfig(target="y", features=["a", "b"])
        with pytest.raises(ValueError, match="model must not be None"):
            compute_time_shap(None, {"a": [1.0], "b": [1.0]}, cfg)
        with pytest.raises(ValueError, match="Mismatched"):
            compute_time_shap(object(), {"a": [1.0, 2.0], "b": [1.0]}, cfg)
        with pytest.raises(ValueError, match="finite"):
            compute_time_shap(object(), {"a": [float("nan")], "b": [1.0]}, cfg)
        with pytest.raises(ValueError, match="bool"):
            compute_time_shap(object(), {"a": [True], "b": [1.0]}, cfg)


# ---------------------------------------------------------------------------
# 8. ShapExplainerService hardening
# ---------------------------------------------------------------------------


class TestShapExplainerHardening:
    def _mock_cache(self) -> Mock:
        cache = Mock(spec=CacheService)
        cache.get_shap_explanation = AsyncMock(return_value=None)
        cache.set_shap_explanation = AsyncMock(return_value=True)
        return cache

    def test_state_hash_and_observation_validation(self) -> None:
        service = ShapExplainerService(self._mock_cache())
        inputs = _make_problem_inputs()

        assert service._compute_state_hash(inputs, 0) == service._compute_state_hash(
            inputs, 0
        )
        with pytest.raises(ValueError, match="hour must be non-negative"):
            service._compute_state_hash(inputs, -1)
        with pytest.raises(ValueError, match="hour must be an integer"):
            service._compute_state_hash(inputs, True)

        # ProblemInputs rejects non-finite forecasts at construction (#273); the
        # explainer re-checks inputs built without validation.
        with pytest.raises(ValueError, match="finite"):
            _make_problem_inputs(pv_forecast_p50=[float("nan"), 1.0, 1.0, 1.0])
        bad_inputs = inputs.model_copy(
            update={"pv_forecast_p50": [float("nan"), 1.0, 1.0, 1.0]}
        )
        with pytest.raises(ValueError, match="finite"):
            service._compute_state_hash(bad_inputs, 0)
        with pytest.raises(ValueError, match="finite"):
            service._extract_observation(bad_inputs, soc_kwh=1.0, hour=0)
        with pytest.raises(ValueError, match="finite"):
            service._extract_observation(inputs, soc_kwh=float("inf"), hour=0)

        # AssetSpec rejects negative capacity at construction (#273); the
        # explainer re-checks assets built without validation.
        with pytest.raises(ValueError, match="greater than or equal to 0"):
            AssetSpec(
                asset_id=1,
                asset_type="BATTERY",
                capacity_kw=5.0,
                capacity_kwh=-10.0,
            )
        neg_cap_inputs = _make_problem_inputs(
            assets=[
                AssetSpec(
                    asset_id=1,
                    asset_type="BATTERY",
                    capacity_kw=5.0,
                    capacity_kwh=10.0,
                ).model_copy(update={"capacity_kwh": -10.0})
            ]
        )
        with pytest.raises(ValueError, match="non-negative"):
            service._extract_observation(neg_cap_inputs, soc_kwh=2.0, hour=0)

    @pytest.mark.asyncio
    async def test_corrupted_cache_falls_through_and_2d_kernel_output_flattened(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        cache = self._mock_cache()
        cache.get_shap_explanation = AsyncMock(
            return_value={
                "feature_values": [0.0, 1.0, 2.0, 0.5, float("nan")],
                "shap_values": [0.1, 0.2, 0.3, 0.4, 0.5],
                "base_value": 0.0,
            }
        )
        service = ShapExplainerService(cache)
        inputs = _make_problem_inputs()
        solution = _make_solution()

        with (
            patch(
                "app.services.shap_explainer.shap.DeepExplainer",
                side_effect=RuntimeError("unsupported policy"),
            ),
            patch("app.services.shap_explainer.shap.KernelExplainer") as mock_ke_cls,
            caplog.at_level(logging.WARNING),
        ):
            mock_ke = Mock()
            mock_ke.shap_values = Mock(
                return_value=np.array([[0.1, -0.3, 0.2, 0.4, -0.5]])
            )
            mock_ke.expected_value = np.array([0.12])
            mock_ke_cls.return_value = mock_ke

            model = Mock()
            model.predict = Mock(return_value=(np.array([0.5]), None))

            exp = await service.explain_hour(model, inputs, solution, hour=1)

        assert exp.shap_values == pytest.approx([0.1, -0.3, 0.2, 0.4, -0.5])
        assert exp.base_value == pytest.approx(0.12)
        assert any("malformed cached SHAP" in r.message for r in caplog.records)
        cache.set_shap_explanation.assert_called_once()

        # Verify flattened output works cleanly with aggregate_temporal + get_top_features
        agg = service.aggregate_temporal([exp], period="daily")
        assert agg["price"] == pytest.approx(0.5)
        top = service.get_top_features([exp], top_k=2)
        assert [name for name, _ in top] == ["price", "soc"]

    @pytest.mark.asyncio
    async def test_rejects_non_finite_shap_output_and_empty_expected_value(
        self,
    ) -> None:
        service = ShapExplainerService(self._mock_cache())
        inputs = _make_problem_inputs()
        solution = _make_solution()

        class SimpleModel:
            def predict(
                self, observation: np.ndarray, *, deterministic: bool = True
            ) -> tuple[np.ndarray, None]:
                return np.zeros((len(observation), 1)), None

        with patch("app.services.shap_explainer.shap.KernelExplainer") as mock_ke_cls:
            mock_ke = Mock()
            mock_ke.shap_values = Mock(
                return_value=np.array([[0.1, float("nan"), 0.2, 0.4, -0.5]])
            )
            mock_ke.expected_value = 0.0
            mock_ke_cls.return_value = mock_ke

            with pytest.raises(ValueError, match="non-finite"):
                await service.explain_hour(
                    SimpleModel(), inputs, solution, hour=0, use_cache=False
                )

        with patch("app.services.shap_explainer.shap.KernelExplainer") as mock_ke_cls:
            mock_ke = Mock()
            mock_ke.shap_values = Mock(
                return_value=np.array([[0.1, 0.2, 0.3, 0.4, 0.5]])
            )
            mock_ke.expected_value = np.array([])
            mock_ke_cls.return_value = mock_ke

            with pytest.raises(ValueError, match="must not be empty"):
                await service.explain_hour(
                    SimpleModel(), inputs, solution, hour=0, use_cache=False
                )

    def test_hourly_shap_dataclass_and_aggregation_edge_cases(self) -> None:
        service = ShapExplainerService(self._mock_cache())

        with pytest.raises(ValueError, match="equal length"):
            HourlyShapExplanation(
                algorithm="sac",
                hour=0,
                feature_names=["a", "b"],
                feature_values=[1.0, 2.0],
                shap_values=[0.1],
                base_value=0.0,
            )
        with pytest.raises(ValueError, match="finite"):
            HourlyShapExplanation(
                algorithm="sac",
                hour=0,
                feature_names=["a"],
                feature_values=[1.0],
                shap_values=[float("nan")],
                base_value=0.0,
            )

        assert service.aggregate_temporal([], period="daily") == {}
        assert service.get_top_features([], top_k=3) == []

        exp = HourlyShapExplanation(
            algorithm="sac",
            hour=0,
            feature_names=["b", "a"],
            feature_values=[1.0, 2.0],
            shap_values=[0.3, -0.3],
            base_value=0.0,
        )
        # Deterministic alphabetical tie-break when absolute importance ties
        assert service.get_top_features([exp], top_k=2) == [("a", 0.3), ("b", 0.3)]
        assert service.get_top_features([exp], top_k=0) == []

        with pytest.raises(ValueError, match="Invalid aggregation period"):
            service.aggregate_temporal([exp], period="weekly")
        with pytest.raises(ValueError, match="top_k"):
            service.get_top_features([exp], top_k=-1)
        with pytest.raises(ValueError, match="top_k"):
            service.get_top_features([exp], top_k=True)
