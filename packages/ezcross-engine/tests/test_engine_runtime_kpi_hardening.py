"""Hardening tests for ezcross-engine core runtime and KPI modules (Issue #408).

Covers:
  - ezcross_engine.engine (immutable map, safe dotted loading, narrowed fallback)
  - ezcross_engine.env (finite/bool/bounds guards, action validation, SoC isolation)
  - ezcross_engine.network (bounds, duplicate names, step validation, strict net_load)
  - ezcross_engine.registry (immutability, fresh defensive copies, catalog invariants)
  - ezcross_engine.kpi.metrics (non-finite/bool rejection, zero-division, bounds)
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import cast

import numpy as np
import pytest
from pydantic import ValidationError

from ezcross_engine import (
    Building,
    District,
    ForecastBundle,
    Network,
    Scenario,
    run_optimization,
)
from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch
from ezcross_engine.data import CarbonIntensity, EnergyProfile, PricingSchedule
from ezcross_engine.devices import Battery
from ezcross_engine.engine import _ALGORITHM_CLASS_MAP, _load_algorithm
from ezcross_engine.env import ACTION_SET, AgentSpec, EzcrossMultiAgentEnv, StepOutput
from ezcross_engine.kpi.metrics import _EMISSION_FACTORS, compute_kpis
from ezcross_engine.network import NetworkStepResult
from ezcross_engine.registry import (
    AlgorithmInfo,
    EngineInfo,
    _validate_catalog,
    list_algorithms,
    list_engines,
)
from ezcross_engine.results import (
    AlgorithmMetadata,
    HourlyDispatch,
    OptimisationStatus,
    Solution,
)
from ezcross_engine.timeseries import TimeSeries


def _series(kind: str, values: tuple[float, ...], *, unit: str = "kW") -> TimeSeries:
    start = datetime(2025, 1, 1)
    return TimeSeries(
        timestamps=tuple(start + timedelta(hours=i) for i in range(len(values))),
        values=values,
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _battery(capacity_kwh: float = 10.0) -> Battery:
    return Battery(
        name="bess",
        capacity_kwh=capacity_kwh,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
        soc_min=0.1,
        soc_max=0.9,
        soc_initial=0.5,
    )


def _district(
    name: str = "lec-1",
    *,
    horizon: int = 4,
    with_battery: bool = True,
    transformer_limit_kw: float | None = 20.0,
    demand_values: tuple[float, ...] | None = None,
    pv_values: tuple[float, ...] | None = None,
) -> District:
    demand = demand_values if demand_values is not None else tuple([2.0] * horizon)
    pv = pv_values if pv_values is not None else tuple([0.5] * horizon)
    return District(
        name=name,
        buildings=(
            Building(
                name=f"{name}-b0",
                energy_profile=EnergyProfile(values=demand),
                pv_generation=EnergyProfile(values=pv),
                battery=_battery() if with_battery else None,
            ),
            Building(
                name=f"{name}-b1",
                energy_profile=EnergyProfile(values=demand),
            ),
        ),
        grid_limit_kw=50.0,
        transformer_limit_kw=transformer_limit_kw,
        horizon_hours=horizon,
    )


def _scenario(horizon: int = 4) -> Scenario:
    district = _district(horizon=horizon)
    forecast = ForecastBundle(
        demand=_series("electric_demand", tuple([4.0] * horizon)),
        pv=_series("pv_generation", tuple([1.0] * horizon)),
        price=_series("price", tuple([0.2] * horizon), unit="EUR/kWh"),
    )
    return Scenario(
        name="hardening-scenario",
        district=district,
        forecasts=forecast,
        horizon_hours=horizon,
    )


class _RaisingAlgo(OptimizationAlgorithm):
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    @property
    def name(self) -> str:
        return "raising_algo"

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        raise self._exc

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(name=self.name)


class _BadReturnAlgo(OptimizationAlgorithm):
    @property
    def name(self) -> str:
        return "bad_return_algo"

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        return cast("Solution", {"not": "a solution"})

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(name=self.name)


# ── 1. engine.py hardening ────────────────────────────────────────────────────


class TestEngineHardening:
    def test_algorithm_class_map_is_immutable(self) -> None:
        with pytest.raises(TypeError):
            _ALGORITHM_CLASS_MAP["injected"] = "os.system"  # type: ignore[index]

    @pytest.mark.parametrize(
        "bad_name",
        ["", "   ", "unknown_slug", ".Foo", "pkg.", "pkg..Foo", "123.Foo"],
    )
    def test_load_algorithm_rejects_malformed_paths(self, bad_name: str) -> None:
        with pytest.raises(ValueError, match="Unknown algorithm"):
            _load_algorithm(bad_name)

    def test_load_algorithm_rejects_missing_class(self) -> None:
        with pytest.raises(ValueError, match="not found in module"):
            _load_algorithm("ezcross_engine.algorithms.rule_based.NoSuchAlgo")

    @pytest.mark.parametrize(
        "bad_target",
        [
            "builtins.dict",
            "os.system",
            "ezcross_engine.algorithms.base.OptimizationAlgorithm",
        ],
    )
    def test_load_algorithm_rejects_non_algorithm_or_abstract_targets(
        self, bad_target: str
    ) -> None:
        with pytest.raises(TypeError, match="concrete OptimizationAlgorithm"):
            _load_algorithm(bad_target)

    def test_run_optimization_validates_argument_types(self) -> None:
        scenario = _scenario()
        with pytest.raises(TypeError, match="scenario must be"):
            run_optimization("not-a-scenario")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="forecast must be"):
            run_optimization(scenario, "bad-forecast")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="fallback_on_error must be a bool"):
            run_optimization(scenario, fallback_on_error=1)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="forecast is required"):
            run_optimization(scenario.district)

    @pytest.mark.parametrize(
        "exc",
        [
            ValueError("bad solver param"),
            RuntimeError("infeasible"),
            ZeroDivisionError("div0"),
        ],
    )
    def test_run_optimization_falls_back_on_operational_errors(
        self, exc: Exception
    ) -> None:
        solution = run_optimization(
            _scenario(),
            algorithm=_RaisingAlgo(exc),
            fallback_on_error=True,
        )
        assert solution.status is OptimisationStatus.FALLBACK
        assert solution.metadata.extra_info["original_algorithm"] == "raising_algo"
        assert solution.metadata.extra_info["fallback_algorithm"] == "rule_based"
        assert str(exc) in solution.metadata.extra_info["fallback_reason"]

    @pytest.mark.parametrize(
        "exc",
        [
            NotImplementedError("todo"),
            TypeError("bug in caller"),
            AttributeError("missing attr"),
        ],
    )
    def test_run_optimization_does_not_swallow_programming_errors(
        self, exc: Exception
    ) -> None:
        with pytest.raises(type(exc)):
            run_optimization(
                _scenario(),
                algorithm=_RaisingAlgo(exc),
                fallback_on_error=True,
            )

    def test_run_optimization_rejects_non_solution_return(self) -> None:
        with pytest.raises(TypeError, match="expected Solution"):
            run_optimization(_scenario(), algorithm=_BadReturnAlgo())

    def test_rule_based_errors_do_not_recurse_into_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _boom(*_args: object, **_kwargs: object) -> Solution:
            raise RuntimeError("rule_based failure")

        monkeypatch.setattr(RuleBasedDispatch, "solve", _boom)
        with pytest.raises(RuntimeError, match="rule_based failure"):
            run_optimization(
                _scenario(), algorithm="rule_based", fallback_on_error=True
            )


# ── 2. env.py hardening ───────────────────────────────────────────────────────


class TestEnvHardening:
    def test_agent_spec_and_step_output_validation(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            AgentSpec(name="   ", has_battery=False, max_power_kw=0.0)
        with pytest.raises(TypeError, match="bool"):
            AgentSpec(name="a", has_battery=1, max_power_kw=0.0)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="not bool"):
            AgentSpec(name="a", has_battery=True, max_power_kw=True)
        with pytest.raises(ValueError, match="finite"):
            AgentSpec(name="a", has_battery=True, max_power_kw=float("nan"))
        with pytest.raises(ValueError, match=">= 0.0"):
            AgentSpec(name="a", has_battery=True, max_power_kw=-1.0)

        with pytest.raises(ValueError, match="finite"):
            StepOutput(observations={}, reward=float("inf"), terminated=False, info={})
        with pytest.raises(TypeError, match="not bool"):
            StepOutput(observations={}, reward=True, terminated=False, info={})
        with pytest.raises(TypeError, match="terminated must be a bool"):
            StepOutput(
                observations={},
                reward=0.0,
                terminated=1,  # type: ignore[arg-type]
                info={},
            )

    def test_env_rejects_invalid_constructor_inputs(self) -> None:
        with pytest.raises(TypeError, match="District"):
            EzcrossMultiAgentEnv("not-a-district")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="ForecastBundle"):
            EzcrossMultiAgentEnv(_district(), forecast="bad")  # type: ignore[arg-type]

        # Duplicate building names: District rejects them; bypass it to reach the env.
        with pytest.raises(ValidationError, match="Duplicate building name"):
            District(
                name="dup",
                buildings=(
                    Building(name="same", energy_profile=EnergyProfile(values=(1.0,))),
                    Building(name="same", energy_profile=EnergyProfile(values=(2.0,))),
                ),
                horizon_hours=1,
            )
        district = _district()
        dup_district = district.model_copy(
            update={
                "buildings": tuple(
                    b.model_copy(update={"name": "same"}) for b in district.buildings
                )
            }
        )
        with pytest.raises(ValueError, match="duplicate building name"):
            EzcrossMultiAgentEnv(dup_district)

        # Invalid transformer limits (non-positive, NaN, Inf, bool)
        for bad_limit in (0.0, -5.0, float("nan"), float("inf")):
            with pytest.raises(ValidationError, match="transformer_limit_kw"):
                _district(transformer_limit_kw=bad_limit)
            with pytest.raises(ValueError, match="district.transformer_limit_kw must"):
                EzcrossMultiAgentEnv(
                    _district().model_copy(update={"transformer_limit_kw": bad_limit})
                )
        bool_limit_district = _district().model_copy(
            update={"transformer_limit_kw": True}
        )
        with pytest.raises(TypeError, match="transformer_limit_kw"):
            EzcrossMultiAgentEnv(bool_limit_district)

        # Non-finite energy profile: EnergyProfile rejects NaN; bypass it.
        nan_demand = (1.0, float("nan"), 1.0, 1.0)
        with pytest.raises(ValidationError, match="finite number"):
            _district(demand_values=nan_demand)
        first, *rest = district.buildings
        nan_profile = first.energy_profile.model_copy(update={"values": nan_demand})
        nan_district = district.model_copy(
            update={
                "buildings": (
                    first.model_copy(update={"energy_profile": nan_profile}),
                    *rest,
                )
            }
        )
        with pytest.raises(ValueError, match=r"energy_profile\.values\[1\] must be"):
            EzcrossMultiAgentEnv(nan_district)

        # Non-finite forecast price: TimeSeries rejects Inf; bypass it.
        inf_price = (0.2, float("inf"), 0.2, 0.2)
        with pytest.raises(ValidationError, match="finite number"):
            _series("price", inf_price, unit="EUR/kWh")
        bad_forecast = ForecastBundle(
            demand=_series("electric_demand", (2.0, 2.0, 2.0, 2.0)),
            pv=_series("pv_generation", (0.5, 0.5, 0.5, 0.5)),
            price=_series("price", (0.2,) * 4, unit="EUR/kWh").model_copy(
                update={"values": inf_price}
            ),
        )
        with pytest.raises(ValueError, match=r"forecast\.price\.values\[1\] must be"):
            EzcrossMultiAgentEnv(_district(), forecast=bad_forecast)

    def test_env_step_rejects_bad_action_indices(self) -> None:
        env = EzcrossMultiAgentEnv(_district())
        env.reset()

        with pytest.raises(TypeError, match="mapping"):
            env.step([0, 1])  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="Unknown agent"):
            env.step({"ghost-house": 2})
        with pytest.raises(TypeError, match="not bool"):
            env.step({"lec-1-b0": True})
        with pytest.raises(TypeError, match="int"):
            env.step({"lec-1-b0": 1.5})  # type: ignore[dict-item]
        with pytest.raises(TypeError, match="int"):
            env.step({"lec-1-b0": float("nan")})  # type: ignore[dict-item]
        with pytest.raises(ValueError, match="out of range"):
            env.step({"lec-1-b0": -1})
        with pytest.raises(ValueError, match="out of range"):
            env.step({"lec-1-b0": len(ACTION_SET)})

        # numpy integer index is accepted cleanly
        out = env.step({"lec-1-b0": np.int64(2)})  # type: ignore[dict-item]
        assert math.isfinite(out.reward)

    def test_env_step_soc_isolation_and_single_hour_horizon(self) -> None:
        env = EzcrossMultiAgentEnv(_district(horizon=1))
        obs0 = env.reset()
        assert obs0["lec-1-b0"][0] == 0.0

        out = env.step({"lec-1-b0": ACTION_SET.index(1.0)})
        assert out.terminated is True
        assert out.observations == {}

        # Mutating returned info['soc_state'] must not leak into env internal SoC
        returned_soc = out.info["soc_state"]
        assert isinstance(returned_soc, dict)
        returned_soc["lec-1-b0"] = 9999.0
        post_obs = env.observe()
        assert 0.0 <= post_obs["lec-1-b0"][0] <= 1.0
        assert post_obs["lec-1-b0"][3] <= 1.0
        assert all(math.isfinite(v) for v in env.global_state)


# ── 3. network.py hardening ───────────────────────────────────────────────────


class TestNetworkHardening:
    def test_network_step_result_validation(self) -> None:
        with pytest.raises(ValueError, match="finite"):
            NetworkStepResult(net_import_kw=float("nan"), reward=0.0)
        with pytest.raises(TypeError, match="not bool"):
            NetworkStepResult(net_import_kw=True, reward=0.0)
        with pytest.raises(TypeError, match="terminated must be a bool"):
            NetworkStepResult(
                net_import_kw=1.0,
                reward=0.0,
                terminated=1,  # type: ignore[arg-type]
            )

    @pytest.mark.parametrize(
        "bad_limit",
        [0.0, -10.0, float("nan"), float("inf"), float("-inf"), True],
    )
    def test_network_rejects_invalid_substation_limit(self, bad_limit: object) -> None:
        with pytest.raises(ValidationError):
            Network(
                districts=(_district("lec-1"),),
                substation_limit_kw=bad_limit,  # type: ignore[arg-type]
                horizon_hours=4,
            )

    def test_network_rejects_bool_bounds_blank_name_and_duplicates(self) -> None:
        d1 = _district("lec-1")
        with pytest.raises(ValidationError):
            Network(name="   ", districts=(d1,), horizon_hours=4)
        with pytest.raises(ValidationError):
            Network(districts=(d1,), horizon_hours=True)
        with pytest.raises(ValidationError):
            Network(districts=(d1,), timestep_minutes=True)
        with pytest.raises(ValidationError):
            Network(districts=(d1, _district("lec-1")), horizon_hours=4)

        # EnergyProfile rejects NaN; bypass it to reach the Network guard.
        nan_demand = (1.0, float("nan"), 1.0, 1.0)
        with pytest.raises(ValidationError, match="finite number"):
            _district("lec-nan", demand_values=nan_demand)
        nan_d = _district("lec-nan")
        first, *rest = nan_d.buildings
        nan_profile = first.energy_profile.model_copy(update={"values": nan_demand})
        nan_d = nan_d.model_copy(
            update={
                "buildings": (
                    first.model_copy(update={"energy_profile": nan_profile}),
                    *rest,
                )
            }
        )
        with pytest.raises(ValidationError, match="energy_profile must be finite"):
            Network(districts=(nan_d,), horizon_hours=4)

    def test_network_net_load_rejects_mismatched_district_lengths(self) -> None:
        d_short = _district("lec-short", horizon=2)
        d_long = _district("lec-long", horizon=4)
        net = Network(districts=(d_short, d_long), horizon_hours=2)
        with pytest.raises(ValueError):
            _ = net.net_load

    def test_network_step_validates_hour_actions_and_soc(self) -> None:
        d1 = _district("lec-1", horizon=4)
        net = Network(districts=(d1,), substation_limit_kw=10.0, horizon_hours=4)
        soc = net.reset()

        with pytest.raises(TypeError, match="not bool"):
            net.step({}, hour=True, soc_state=soc)
        with pytest.raises(TypeError, match="int"):
            net.step({}, hour=0.5, soc_state=soc)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="hour out of range"):
            net.step({}, hour=-1, soc_state=soc)
        with pytest.raises(ValueError, match="hour out of range"):
            net.step({}, hour=4, soc_state=soc)

        with pytest.raises(ValueError, match="Unknown district"):
            net.step({"unknown-lec": {}}, hour=0, soc_state=soc)
        with pytest.raises(ValueError, match="finite"):
            net.step({"lec-1": {"lec-1-b0": float("nan")}}, hour=0, soc_state=soc)
        with pytest.raises(TypeError, match="not bool"):
            net.step({"lec-1": {"lec-1-b0": True}}, hour=0, soc_state=soc)

        with pytest.raises(ValueError, match="Unknown district"):
            net.step({}, hour=0, soc_state={"unknown-lec": {}})
        with pytest.raises(ValueError, match=">= 0.0"):
            net.step({}, hour=0, soc_state={"lec-1": {"lec-1-b0": -1.0}})
        with pytest.raises(ValueError, match="finite"):
            net.step({}, hour=0, soc_state={"lec-1": {"lec-1-b0": float("inf")}})
        with pytest.raises(TypeError, match="not bool"):
            net.step({}, hour=0, soc_state={"lec-1": {"lec-1-b0": False}})

        # Valid step does not mutate input soc_state
        soc_snapshot = {k: dict(v) for k, v in soc.items()}
        result = net.step({"lec-1": {"lec-1-b0": 2.0}}, hour=0, soc_state=soc)
        assert soc == soc_snapshot
        assert math.isfinite(result.net_import_kw)
        assert math.isfinite(result.reward)


# ── 4. registry.py hardening ──────────────────────────────────────────────────


class TestRegistryHardening:
    def test_dataclasses_validate_and_are_frozen_slotted(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            EngineInfo(id="", name="n", description="d")
        with pytest.raises(TypeError, match="str"):
            EngineInfo(id=123, name="n", description="d")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="non-empty"):
            AlgorithmInfo(
                id="a", name="n", description="d", service="  ", engine_id="ezcross"
            )

        eng = list_engines()[0]
        assert not hasattr(eng, "__dict__")
        with pytest.raises(AttributeError):
            eng.id = "mutated"  # type: ignore[misc]
        with pytest.raises(AttributeError):
            object.__setattr__(eng, "extra", 1)

    def test_returned_lists_do_not_expose_mutable_shared_state(self) -> None:
        engines_before = list_engines()
        engines_before.clear()
        assert len(list_engines()) >= 1

        algos_before = list_algorithms()
        original_count = len(algos_before)
        algos_before.pop()
        assert len(list_algorithms()) == original_count

    def test_list_algorithms_type_checks_filters(self) -> None:
        with pytest.raises(TypeError, match="engine_id"):
            list_algorithms(engine_id=123)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="service"):
            list_algorithms(service=True)  # type: ignore[arg-type]
        assert list_algorithms(engine_id="nonexistent") == []
        assert list_algorithms(service="") == []

    def test_validate_catalog_rejects_duplicates_and_orphan_algorithms(self) -> None:
        e1 = EngineInfo(id="eng", name="E", description="D")
        with pytest.raises(ValueError, match="Duplicate engine"):
            _validate_catalog((e1, e1), ())

        orphan = AlgorithmInfo(
            id="a1", name="A", description="D", service="opt", engine_id="missing"
        )
        with pytest.raises(ValueError, match="unknown engine"):
            _validate_catalog((e1,), (orphan,))

        a1 = AlgorithmInfo(
            id="a1", name="A", description="D", service="opt", engine_id="eng"
        )
        with pytest.raises(ValueError, match="Duplicate algorithm"):
            _validate_catalog((e1,), (a1, a1))


# ── 5. kpi/metrics.py hardening ───────────────────────────────────────────────


def _dispatch_hour(
    *,
    hour: int = 0,
    pv_kw: float = 0.0,
    battery_charge_kw: float = 0.0,
    battery_discharge_kw: float = 0.0,
    grid_import_kw: float = 0.0,
    grid_export_kw: float = 0.0,
    battery_soc: float = 0.0,
    demand_kw: float = 0.0,
) -> HourlyDispatch:
    return HourlyDispatch(
        hour=hour,
        pv_kw=pv_kw,
        battery_charge_kw=battery_charge_kw,
        battery_discharge_kw=battery_discharge_kw,
        grid_import_kw=grid_import_kw,
        grid_export_kw=grid_export_kw,
        battery_soc=battery_soc,
        demand_kw=demand_kw,
    )


class TestKpiMetricsHardening:
    def test_emission_factors_mapping_is_immutable(self) -> None:
        with pytest.raises(TypeError):
            _EMISSION_FACTORS["NL"] = 999.0  # type: ignore[index]

    def test_zero_denominators_do_not_divide_by_zero(self) -> None:
        # Zero PV, zero demand, zero baseline peak
        kpis = compute_kpis((_dispatch_hour(),), baseline_peak_kw=0.0)
        assert kpis.self_consumption_pct == 0.0
        assert kpis.self_sufficiency_pct == 0.0
        assert kpis.peak_reduction_pct == 0.0
        assert kpis.total_cost_eur == 0.0
        assert kpis.co2_kg == 0.0

    def test_heavy_battery_discharge_clamps_pv_used_non_negative(self) -> None:
        # battery_discharge_kw > demand_kw + battery_charge_kw previously caused
        # negative pv_used_on_site and crashed KPIs Pydantic validation.
        kpis = compute_kpis(
            (
                _dispatch_hour(
                    hour=0,
                    pv_kw=10.0,
                    demand_kw=2.0,
                    battery_charge_kw=0.0,
                    battery_discharge_kw=5.0,
                    grid_export_kw=13.0,
                ),
            )
        )
        assert 0.0 <= kpis.self_consumption_pct <= 100.0
        assert 0.0 <= kpis.self_sufficiency_pct <= 100.0
        assert kpis.self_consumption_pct == 0.0
        assert kpis.self_sufficiency_pct == 0.0

    def test_negative_wholesale_prices_are_supported(self) -> None:
        pricing = PricingSchedule(import_prices=(-0.05,), export_prices=(0.02,))
        kpis = compute_kpis(
            (_dispatch_hour(hour=0, grid_import_kw=10.0, demand_kw=10.0),),
            pricing=pricing,
            country=" nl ",
            baseline_peak_kw=20.0,
        )
        assert kpis.total_cost_eur == pytest.approx(-0.5)
        assert kpis.co2_kg == pytest.approx(4.5)
        assert kpis.peak_reduction_pct == pytest.approx(50.0)

    def test_rejects_empty_and_invalid_container_types(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            compute_kpis(())
        with pytest.raises(TypeError, match="sequence"):
            compute_kpis("not-dispatch")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="HourlyDispatch"):
            compute_kpis(["bad"])  # type: ignore[list-item]
        with pytest.raises(TypeError, match="PricingSchedule"):
            compute_kpis((_dispatch_hour(),), pricing="bad")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="CarbonIntensity"):
            compute_kpis((_dispatch_hour(),), carbon="bad")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="country must be a str"):
            compute_kpis((_dispatch_hour(),), country=123)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="non-empty ISO country code"):
            compute_kpis((_dispatch_hour(),), country="   ")

    @pytest.mark.parametrize(
        ("bad_baseline", "exc_type"),
        [
            (float("nan"), ValueError),
            (float("inf"), ValueError),
            (float("-inf"), ValueError),
            (-1.0, ValueError),
            (True, TypeError),
        ],
    )
    def test_rejects_invalid_baseline_peak(
        self, bad_baseline: object, exc_type: type[Exception]
    ) -> None:
        with pytest.raises(exc_type):
            compute_kpis(
                (_dispatch_hour(),),
                baseline_peak_kw=bad_baseline,  # type: ignore[arg-type]
            )

    def test_rejects_non_finite_and_bool_dispatch_pricing_and_carbon(self) -> None:
        # Non-finite HourlyDispatch field
        inf_record = HourlyDispatch.model_construct(
            hour=0,
            pv_kw=0.0,
            battery_charge_kw=0.0,
            battery_discharge_kw=0.0,
            grid_import_kw=float("inf"),
            grid_export_kw=0.0,
            battery_soc=0.0,
            demand_kw=1.0,
        )
        with pytest.raises(ValueError, match="finite"):
            compute_kpis((inf_record,))

        # Bool HourlyDispatch field
        bool_record = HourlyDispatch.model_construct(
            hour=True,
            pv_kw=0.0,
            battery_charge_kw=0.0,
            battery_discharge_kw=0.0,
            grid_import_kw=1.0,
            grid_export_kw=0.0,
            battery_soc=0.0,
            demand_kw=1.0,
        )
        with pytest.raises(TypeError, match="not bool"):
            compute_kpis((bool_record,))

        # Non-finite pricing: PricingSchedule rejects NaN; bypass it. The bad
        # price sits past the single dispatch hour, so only the up-front input
        # check (not the per-hour lookup) can reject it.
        with pytest.raises(ValidationError, match="finite number"):
            PricingSchedule(
                import_prices=(0.25, float("nan")), export_prices=(0.05, 0.05)
            )
        bad_pricing = PricingSchedule.model_construct(
            import_prices=(0.25, float("nan")), export_prices=(0.05, 0.05)
        )
        with pytest.raises(ValueError, match=r"pricing\.import_prices\[1\] must be"):
            compute_kpis((_dispatch_hour(),), pricing=bad_pricing)

        # Negative or non-finite carbon: CarbonIntensity rejects both; bypass it.
        for bad_factor, schema_msg, guard_msg in (
            (-0.1, "greater than or equal to 0", "must be >= 0.0"),
            (float("inf"), "finite number", "must be finite"),
        ):
            with pytest.raises(ValidationError, match=schema_msg):
                CarbonIntensity(values=(0.4, bad_factor))
            with pytest.raises(ValueError, match=rf"carbon\.values\[1\] {guard_msg}"):
                compute_kpis(
                    (_dispatch_hour(),),
                    carbon=CarbonIntensity.model_construct(
                        values=(0.4, bad_factor), country="NL"
                    ),
                )

    def test_rejects_float_overflow_on_sum(self) -> None:
        huge = _dispatch_hour(hour=0, grid_import_kw=1e308, demand_kw=1e308)
        with pytest.raises(ValueError, match="finite"):
            compute_kpis((huge, huge))

    def test_unknown_country_uses_default_emission_factor(self) -> None:
        kpis = compute_kpis(
            (_dispatch_hour(hour=0, grid_import_kw=10.0, demand_kw=10.0),),
            country="ZZ",
        )
        assert kpis.co2_kg == pytest.approx(4.0)


class TestVerifierRound13Regressions:
    """Regressions for PR #411 independent verifier findings."""

    def test_recursion_error_propagates_without_fallback(self) -> None:
        class _RecursionAlgo(OptimizationAlgorithm):
            @property
            def name(self) -> str:
                return "recursion_boom"

            def metadata(self) -> AlgorithmMetadata:
                return AlgorithmMetadata(name=self.name)

            def solve(
                self,
                district: District | Scenario,
                forecast: ForecastBundle | None = None,
            ) -> Solution:
                raise RecursionError("maximum recursion depth exceeded")

        with pytest.raises(RecursionError, match="maximum recursion depth"):
            run_optimization(
                _scenario(),
                algorithm=_RecursionAlgo(),
                fallback_on_error=True,
            )

    def test_env_step_does_not_mutate_state_on_validation_failure(self) -> None:
        district = _district(horizon=4)
        huge_forecast = ForecastBundle(
            demand=_series("demand", (1.0,) * 4),
            pv=_series("pv", (0.0,) * 4),
            price=_series("price", (1e308,) * 4, unit="EUR/kWh"),
        )
        env = EzcrossMultiAgentEnv(district, forecast=huge_forecast)
        env.reset()
        soc_before = dict(env._soc)
        hour_before = env._hour
        done_before = env._done

        with pytest.raises(ValueError, match="result.reward must be finite"):
            env.step({district.buildings[0].name: 4})

        assert env._soc == soc_before
        assert env._hour == hour_before
        assert env._done == done_before

    @pytest.mark.parametrize("bad_ts", [0, -15, True, False])
    def test_env_and_network_reject_invalid_district_timestep_minutes(
        self, bad_ts: object
    ) -> None:
        base_d = _district(horizon=4)
        corrupted = base_d.model_copy(update={"timestep_minutes": bad_ts})

        with pytest.raises(ValueError, match="timestep_minutes"):
            EzcrossMultiAgentEnv(corrupted)

        with pytest.raises(ValueError, match="timestep_minutes"):
            Network(
                name="net",
                districts=(corrupted,),
                substation_limit_kw=500.0,
            )
