"""Unit tests for ev_depot_service and Pydantic schemas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from pydantic import ValidationError

from app.models.asset import Asset
from app.models.enums import AssetType
from app.models.environment import Environment
from app.models.lec import LEC
from app.schemas.ev_depot import (
    AfirBoosterSizingRequest,
    EvDepotSessionInput,
    EvDepotSimulationRequest,
)
from app.services import ev_depot_service
from app.services.ev_depot_service import (
    EvDepotNotFoundError,
    EvDepotValidationError,
)


@pytest.fixture(autouse=True)
async def clean_db() -> None:  # type: ignore[override]
    """No-op override: service unit tests use an in-memory AsyncSession stub."""


class _FakeScalarResult:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None

    def scalars(self) -> _FakeScalarResult:
        return self

    def all(self) -> list[Any]:
        return list(self._items)


@dataclass
class _FakeDbSession:
    environment: Environment | None = None
    assets: list[Asset] | None = None
    lecs: list[LEC] | None = None
    _call_idx: int = 0

    async def execute(self, _stmt: Any) -> _FakeScalarResult:
        idx = self._call_idx
        self._call_idx += 1
        if idx == 0:
            return _FakeScalarResult(
                [self.environment] if self.environment is not None else []
            )
        if idx == 1:
            return _FakeScalarResult(self.assets or [])
        return _FakeScalarResult(self.lecs or [])


def _sample_tou_prices(horizon: int = 24) -> list[float]:
    # Expensive evening peak (steps 16..20), cheap overnight (steps 0..7)
    prices: list[float] = []
    for h in range(horizon):
        if 16 <= h <= 20:
            prices.append(0.45)
        elif 0 <= h <= 6:
            prices.append(0.10)
        else:
            prices.append(0.22)
    return prices


def _sample_sessions(*, with_v2g: bool = True) -> list[dict[str, Any]]:
    v2g_kw = 11.0 if with_v2g else 0.0
    return [
        {
            "session_id": f"ev-{i:02d}",
            "vehicle_id": f"fleet-van-{i:02d}",
            "battery_capacity_kwh": 64.0,
            "arrival_soc": 0.45 if i % 2 == 0 else 0.30,
            "target_soc": 0.85,
            "v2g_min_soc": 0.25,
            "p_charge_max_kw": 22.0,
            "p_v2g_max_kw": v2g_kw,
            "arrival_step": 8 if i < 3 else 10,
            "departure_step": 22 if i < 3 else 24,
        }
        for i in range(6)
    ]


def test_schema_rejects_wrong_session_keys_and_invalid_bounds() -> None:
    # Rejects initial_soc instead of arrival_soc (extra="forbid")
    with pytest.raises(ValidationError):
        EvDepotSessionInput.model_validate(
            {
                "session_id": "s1",
                "battery_capacity_kwh": 60.0,
                "initial_soc": 0.3,
                "target_soc": 0.8,
                "p_charge_max_kw": 11.0,
                "arrival_step": 0,
                "departure_step": 8,
            }
        )

    # Rejects p_discharge_max_kw instead of p_v2g_max_kw
    with pytest.raises(ValidationError):
        EvDepotSessionInput.model_validate(
            {
                "session_id": "s1",
                "battery_capacity_kwh": 60.0,
                "arrival_soc": 0.3,
                "target_soc": 0.8,
                "p_charge_max_kw": 11.0,
                "p_discharge_max_kw": 11.0,
                "arrival_step": 0,
                "departure_step": 8,
            }
        )

    # Rejects departure_step <= arrival_step
    with pytest.raises(ValidationError):
        EvDepotSessionInput.model_validate(
            {
                "session_id": "s1",
                "battery_capacity_kwh": 60.0,
                "arrival_soc": 0.3,
                "target_soc": 0.8,
                "p_charge_max_kw": 11.0,
                "arrival_step": 5,
                "departure_step": 5,
            }
        )

    # Rejects departure_step > horizon_steps
    with pytest.raises(ValidationError):
        EvDepotSimulationRequest.model_validate(
            {
                "horizon_steps": 10,
                "timestep_hours": 1.0,
                "p_site_max_kw": 80.0,
                "sessions": [
                    {
                        "session_id": "s1",
                        "battery_capacity_kwh": 60.0,
                        "arrival_soc": 0.3,
                        "target_soc": 0.8,
                        "p_charge_max_kw": 11.0,
                        "arrival_step": 2,
                        "departure_step": 12,
                    }
                ],
            }
        )

    # Rejects NaN/Inf
    with pytest.raises(ValidationError):
        EvDepotSimulationRequest.model_validate(
            {
                "horizon_steps": 12,
                "p_site_max_kw": float("nan"),
                "sessions": _sample_sessions()[:1],
            }
        )


@pytest.mark.asyncio
async def test_simulate_ev_depot_v1g_vs_v2g_baseline_deltas() -> None:
    prices = [
        0.10,
        0.10,
        0.10,
        0.10,
        0.12,
        0.14,
        0.18,
        0.22,
        0.25,
        0.24,
        0.20,
        0.18,
        0.16,
        0.18,
        0.22,
        0.28,
        0.48,
        0.52,
        0.50,
        0.45,
        0.35,
        0.12,
        0.10,
        0.10,
    ]
    base_load = [20.0] * 16 + [55.0, 60.0, 58.0, 50.0, 35.0, 20.0, 18.0, 18.0]
    sessions = [
        {
            "session_id": f"ev-{i}",
            "battery_capacity_kwh": 70.0,
            "arrival_soc": 0.55,
            "target_soc": 0.85,
            "v2g_min_soc": 0.25,
            "p_charge_max_kw": 22.0,
            "p_v2g_max_kw": 11.0,
            "arrival_step": 14,
            "departure_step": 24,
        }
        for i in range(4)
    ]

    v1g_req = EvDepotSimulationRequest.model_validate(
        {
            "horizon_steps": 24,
            "timestep_hours": 1.0,
            "strategy": "price_v2g",
            "v2g_enabled": False,
            "p_site_max_kw": 100.0,
            "base_load_kw": base_load,
            "price_eur_per_kwh": prices,
            "sessions": sessions,
        }
    )
    v2g_req = EvDepotSimulationRequest.model_validate(
        {
            "horizon_steps": 24,
            "timestep_hours": 1.0,
            "strategy": "price_v2g",
            "v2g_enabled": True,
            "p_site_max_kw": 100.0,
            "base_load_kw": base_load,
            "price_eur_per_kwh": prices,
            "v2g_degradation_cost_eur_per_kwh": 0.02,
            "sessions": sessions,
        }
    )

    fake_db = _FakeDbSession()
    v1g_res = await ev_depot_service.simulate_ev_depot(
        fake_db,  # type: ignore[arg-type]
        v1g_req,
        user_id=1,
    )
    v2g_res = await ev_depot_service.simulate_ev_depot(
        fake_db,  # type: ignore[arg-type]
        v2g_req,
        user_id=1,
    )

    assert v1g_res.energy_reconciled is True
    assert v1g_res.site_cap_respected is True
    assert v1g_res.smart.total_v2g_discharge_kwh == pytest.approx(0.0)
    assert v1g_res.comparison.cost_savings_eur > 0.0

    assert v2g_res.energy_reconciled is True
    assert v2g_res.site_cap_respected is True
    assert v2g_res.smart.v2g_floor_respected is True
    assert v2g_res.smart.total_v2g_discharge_kwh > 0.0
    assert v2g_res.smart.v2g_revenue_eur > 0.0
    assert v2g_res.comparison.cost_savings_eur > v1g_res.comparison.cost_savings_eur


@pytest.mark.asyncio
async def test_simulate_ev_depot_hydrates_from_environment_db() -> None:
    env = Environment(id=7, name="Campus Depot", country="NL", user_id=42)
    chargers = [
        Asset(
            id=1,
            name="Charger A",
            asset_type=AssetType.EV_CHARGER,
            capacity_kw=22.0,
            environment_id=7,
        ),
        Asset(
            id=2,
            name="Charger B",
            asset_type=AssetType.EV_CHARGER,
            capacity_kw=11.0,
            environment_id=7,
        ),
    ]
    lecs = [
        LEC(
            id=3,
            name="Campus Transformer",
            transformer_capacity_kw=120.0,
            environment_id=7,
        )
    ]
    fake_db = _FakeDbSession(environment=env, assets=chargers, lecs=lecs)

    req = EvDepotSimulationRequest.model_validate(
        {
            "environment_id": 7,
            "horizon_steps": 12,
            "timestep_hours": 1.0,
            "strategy": "edf",
            "price_eur_per_kwh": _sample_tou_prices(12),
            "sessions": [
                {
                    "session_id": "s-1",
                    "battery_capacity_kwh": 60.0,
                    "arrival_soc": 0.25,
                    "target_soc": 0.80,
                    "arrival_step": 0,
                    "departure_step": 10,
                },
                {
                    "session_id": "s-2",
                    "battery_capacity_kwh": 50.0,
                    "arrival_soc": 0.30,
                    "target_soc": 0.75,
                    "arrival_step": 1,
                    "departure_step": 11,
                },
            ],
        }
    )

    res = await ev_depot_service.simulate_ev_depot(
        fake_db,  # type: ignore[arg-type]
        req,
        user_id=42,
    )

    assert res.hydration.environment_id == 7
    assert res.hydration.environment_name == "Campus Depot"
    assert res.hydration.ev_charger_count == 2
    assert res.hydration.lec_transformer_capacity_kw == pytest.approx(120.0)
    assert res.hydration.data_source == "environment_db"
    assert len(res.hydration.hydration_notes) >= 2
    assert res.p_site_max_kw == [120.0] * 12
    assert res.energy_reconciled is True


@pytest.mark.asyncio
async def test_foreign_or_missing_environment_raises_404() -> None:
    fake_db = _FakeDbSession(environment=None)
    req = EvDepotSimulationRequest.model_validate(
        {
            "environment_id": 999,
            "horizon_steps": 8,
            "p_site_max_kw": 80.0,
            "sessions": [
                {
                    "session_id": "s-1",
                    "battery_capacity_kwh": 60.0,
                    "arrival_soc": 0.25,
                    "target_soc": 0.80,
                    "p_charge_max_kw": 22.0,
                    "arrival_step": 0,
                    "departure_step": 8,
                }
            ],
        }
    )
    with pytest.raises(EvDepotNotFoundError) as exc_info:
        await ev_depot_service.simulate_ev_depot(
            fake_db,  # type: ignore[arg-type]
            req,
            user_id=1,
        )
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_size_afir_booster_auto_sizing_and_baseline_delta() -> None:
    # 24h profile: daytime demand spikes up to 650 kW on a 400 kW grid cap
    demand = [
        80.0,
        70.0,
        60.0,
        60.0,
        80.0,
        120.0,
        220.0,
        350.0,
        520.0,
        650.0,
        580.0,
        460.0,
        380.0,
        420.0,
        550.0,
        620.0,
        480.0,
        320.0,
        240.0,
        180.0,
        140.0,
        110.0,
        90.0,
        80.0,
    ]
    prices = [
        0.10,
        0.09,
        0.08,
        0.08,
        0.10,
        0.14,
        0.18,
        0.22,
        0.28,
        0.32,
        0.26,
        0.20,
        0.16,
        0.18,
        0.24,
        0.34,
        0.38,
        0.32,
        0.26,
        0.22,
        0.18,
        0.14,
        0.12,
        0.10,
    ]
    req = AfirBoosterSizingRequest.model_validate(
        {
            "charging_demand_kw": demand,
            "dt_hours": 1.0,
            "grid_import_cap_kw": 400.0,
            "spot_price_eur_per_kwh": prices,
            "peak_demand_charge_eur_per_kw": 12.0,
            "auto_size_bess": True,
            "corridor_tier": "ten_t_core",
            "milestone_year": 2027,
            "ldv_chargers_kw": [300.0, 300.0],
            "evaluate_ldv": True,
            "evaluate_hdv": False,
            "grid_upgrade_capex_eur_per_kw": 500.0,
        }
    )

    fake_db = _FakeDbSession()
    res = await ev_depot_service.size_afir_booster(
        fake_db,  # type: ignore[arg-type]
        req,
        user_id=1,
    )

    assert res.bess_sizing is not None
    assert res.bess_sizing.feasible is True
    assert res.bess_sizing.min_bess_power_kw == pytest.approx(250.0)
    assert res.bess_sizing.min_bess_capacity_kwh is not None
    assert res.bess_sizing.min_bess_capacity_kwh > 0.0
    assert res.baseline_delta.grid_only_unserved_kwh > 0.0
    assert res.baseline_delta.booster_unserved_kwh == pytest.approx(0.0, abs=1e-6)
    assert res.baseline_delta.unserved_energy_avoided_kwh > 0.0
    assert res.baseline_delta.avoided_grid_upgrade_kw == pytest.approx(250.0)
    # Grid cap alone (400 kW) is below 2027 TEN-T core LDV 600 kW pool requirement;
    # 400 kW grid + 250 kW booster = 650 kW >= 600 kW -> unlocks AFIR compliance!
    assert res.baseline_delta.afir_compliant_without_booster is False
    assert res.baseline_delta.afir_compliant_with_booster is True
    assert res.baseline_delta.afir_unlocked_by_booster is True
    assert res.bess_dispatch is not None
    assert res.bess_dispatch.timeseries is not None
    assert len(res.bess_dispatch.timeseries.grid_import_kw) == 24


@pytest.mark.asyncio
async def test_size_afir_booster_fixed_bess_hydrates_from_db() -> None:
    env = Environment(id=9, name="Highway Hub", country="NL", user_id=5)
    assets = [
        Asset(
            id=11,
            name="DC Fast 1",
            asset_type=AssetType.EV_CHARGER,
            capacity_kw=300.0,
            environment_id=9,
        ),
        Asset(
            id=12,
            name="DC Fast 2",
            asset_type=AssetType.EV_CHARGER,
            capacity_kw=300.0,
            environment_id=9,
        ),
        Asset(
            id=13,
            name="Hub Booster",
            asset_type=AssetType.BATTERY,
            capacity_kw=250.0,
            storage_kwh=600.0,
            environment_id=9,
        ),
    ]
    lecs = [
        LEC(
            id=14,
            name="MV Substation",
            transformer_capacity_kw=400.0,
            environment_id=9,
        )
    ]
    fake_db = _FakeDbSession(environment=env, assets=assets, lecs=lecs)

    req = AfirBoosterSizingRequest.model_validate(
        {
            "environment_id": 9,
            "charging_demand_kw": [200.0, 500.0, 550.0, 200.0],
            "dt_hours": 1.0,
            "spot_price_eur_per_kwh": 0.22,
            "auto_size_bess": False,
            "evaluate_ldv": True,
            "evaluate_hdv": False,
            "milestone_year": 2027,
        }
    )

    res = await ev_depot_service.size_afir_booster(
        fake_db,  # type: ignore[arg-type]
        req,
        user_id=5,
    )

    assert res.hydration.environment_id == 9
    assert res.hydration.ev_charger_count == 2
    assert res.hydration.battery_count == 1
    assert res.hydration.battery_capacity_kwh == pytest.approx(600.0)
    assert res.hydration.battery_power_kw == pytest.approx(250.0)
    assert res.bess_sizing is None
    assert res.bess_dispatch is not None
    assert res.baseline_delta.unserved_energy_avoided_kwh > 0.0
    assert res.baseline_delta.afir_unlocked_by_booster is True


@pytest.mark.asyncio
async def test_simulate_missing_lec_and_no_site_cap_raises_422() -> None:
    env = Environment(id=10, name="No-LEC Env", country="NL", user_id=5)
    fake_db = _FakeDbSession(environment=env, assets=[], lecs=[])
    req = EvDepotSimulationRequest.model_validate(
        {
            "environment_id": 10,
            "horizon_steps": 24,
            "sessions": _sample_sessions()[:1],
        }
    )
    with pytest.raises(EvDepotValidationError) as exc_info:
        await ev_depot_service.simulate_ev_depot(
            fake_db,  # type: ignore[arg-type]
            req,
            user_id=5,
        )
    assert exc_info.value.status_code == 422
