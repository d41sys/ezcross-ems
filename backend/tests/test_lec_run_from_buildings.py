"""Community runs for communities that have no saved network table."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.config_parameter import ConfigParameter
from app.models.enums import (
    AssetType,
    BuildingType,
    Country,
    EnvironmentType,
    ProfileKind,
)
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.lec import LEC
from app.models.user import User
from app.services.troef import lec_runner
from app.services.troef.lec_runner import execute_lec_run

HOURS = 8760
NOON_PV = [15.0 if hour % 24 == 12 else 0.0 for hour in range(HOURS)]
# What the battery form stores for the settings that differ from its defaults.
SMALL_BATTERY = {
    "assets.battery_rate": 3,
    "assets.soc_max": 90,
    "assets.soc_min": 10,
    "assets.initial_soc": 50,
}


class Community:
    """Two buildings, A and B, in a community with a 500 kW transformer."""

    def __init__(self, db: AsyncSession, env: Environment, lec: LEC) -> None:
        self.db = db
        self.env = env
        self.lec = lec
        self.a = self._building("A")
        self.b = self._building("B")

    def _building(self, name: str) -> Building:
        building = Building(
            name=name,
            building_type=BuildingType.OFFICE,
            floor_area_m2=100.0,
            environment_id=self.env.id,
            lec_id=self.lec.id,
        )
        self.db.add(building)
        return building

    def profile(
        self, building: Building, kind: ProfileKind, year: int, values: list[float]
    ) -> None:
        self.db.add(
            BuildingTimeSeries(
                building_id=building.id,
                kind=kind,
                year=year,
                values=values,
                cadence_minutes=60,
                unit="kW",
                row_count=len(values),
            )
        )

    async def battery(
        self,
        building: Building | None,
        name: str = "Battery",
        params: dict[str, Any] | None = None,
        *,
        storage_kwh: float | None = 10.0,
    ) -> None:
        asset = Asset(
            name=name,
            asset_type=AssetType.BATTERY,
            capacity_kw=20.0,
            efficiency=0.95,
            storage_kwh=storage_kwh,
            environment_id=self.env.id,
            building_id=building.id if building else None,
        )
        self.db.add(asset)
        await self.db.flush()
        self.db.add_all(
            ConfigParameter(scope="asset", scope_id=asset.id, key=key, value_json=value)
            for key, value in (params or {}).items()
        )

    async def run(
        self,
        year: str = "2025",
        selected: tuple[str, ...] = ("1",),
        **metadata: Any,
    ) -> dict[str, Any]:
        await self.db.commit()
        run = EnvironmentRun(
            environment_id=self.env.id,
            selected_simulation_ids=list(selected),
            input_metadata_snapshot={
                "lec_id": self.lec.id,
                "topologies": {},
                "simulation_rows": [{"id": "1", "year": year}],
                **metadata,
            },
        )
        return (await execute_lec_run(run, self.db))["1"]


@pytest.fixture
async def community(db: AsyncSession) -> Community:
    user = User(email="lec-run@example.com", name="LEC", password_hash="x")
    db.add(user)
    await db.flush()
    env = Environment(
        name="Street",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()
    lec = LEC(
        name="Street",
        transformer_capacity_kw=500.0,
        # An emptied table counts as no table.
        topologies={"Group": []},
        environment_id=env.id,
    )
    db.add(lec)
    await db.flush()
    created = Community(db, env, lec)
    await db.flush()
    return created


async def test_run_uses_the_year_and_batteries_of_the_buildings(
    community: Community,
) -> None:
    for building in (community.a, community.b):
        community.profile(building, ProfileKind.DEMAND, 2025, [10.0] * HOURS)
        community.profile(building, ProfileKind.DEMAND, 2024, [99.0] * HOURS)
    community.profile(community.a, ProfileKind.PV, 2025, NOON_PV)
    community.profile(community.b, ProfileKind.PV, 2025, [0.0] * HOURS)
    await community.battery(community.a, params=SMALL_BATTERY)

    result = await community.run()

    series, hidden = result["series"], result["hidden_fields"]
    assert set(series["demand"]) == {20.0}
    assert result["kpis"]["cap"] == 10.0
    assert series["battery_charge"][12] == pytest.approx(3.0)
    assert series["soc"][12] == pytest.approx(0.385)
    assert series["battery_discharge"][13] == pytest.approx(2.71, abs=0.01)
    assert series["soc"][13] == pytest.approx(0.10)
    assert (hidden["soc_unit"], hidden["soc_min"], hidden["soc_max"]) == (
        "fraction",
        0.1,
        0.9,
    )
    used = hidden["data_used"]
    assert (used["year"], used["network"]) == (2025, "default")
    assert (used["group_limit_kw"], used["building_limit_kw"]) == (500.0, 500.0)
    assert {(b["demand"], b["pv"]) for b in used["buildings"]} == {("stored", "stored")}


async def test_untouched_battery_runs_with_the_form_defaults(
    community: Community,
) -> None:
    """No setting stored: 95 % is the top, 40 kWh the size; B has no data at all."""
    community.profile(community.a, ProfileKind.DEMAND, 2025, [10.0] * HOURS)
    community.profile(community.a, ProfileKind.PV, 2024, NOON_PV)
    await community.battery(community.a, storage_kwh=None)
    await community.battery(None, name="Spare")
    community.lec.transformer_capacity_kw = 250.0
    # An older value of the web form, which runs do not use.
    community.db.add(
        ConfigParameter(
            scope="lec",
            scope_id=community.lec.id,
            key="lec.transformer_kw",
            value_json=100,
        )
    )

    result = await community.run()

    hidden = result["hidden_fields"]
    assert (hidden["soc_min"], hidden["soc_max"]) == (0.1, 0.95)
    assert result["kpis"]["cap"] == 40.0
    used = hidden["data_used"]
    assert used["group_limit_kw"] == 250.0
    assert used["batteries_not_counted"] == ["Spare"]
    by_name = {b["name"]: b for b in used["buildings"]}
    assert (by_name["A"]["pv"], by_name["A"]["pv_other_years"]) == ("none", [2024])
    assert by_name["B"]["demand"] == "sample"


async def test_battery_percentages_of_one_or_less_stay_percentages(
    community: Community,
) -> None:
    for building in (community.a, community.b):
        community.profile(building, ProfileKind.DEMAND, 2025, [10.0] * HOURS)
    await community.battery(
        community.a, params={"assets.soc_min": 1, "assets.cycle_limit_per_day": 0}
    )

    result = await community.run()

    assert result["hidden_fields"]["soc_min"] == 0.01
    # No cycles allowed: the battery stands still.
    assert set(result["series"]["soc"]) == {0.5}


@pytest.mark.parametrize(
    "params",
    [
        {"assets.soc_min": 0.1, "assets.soc_max": 0.9, "assets.initial_soc": 0.5},
        {"assets.initial_soc": 0.5, "assets.charge_efficiency": 0.95},
    ],
)
async def test_battery_fractions_are_not_read_as_percentages(
    community: Community, params: dict[str, Any]
) -> None:
    for building in (community.a, community.b):
        community.profile(building, ProfileKind.DEMAND, 2025, [10.0] * HOURS)
    community.profile(community.a, ProfileKind.PV, 2025, NOON_PV)
    community.profile(community.b, ProfileKind.PV, 2025, [0.0] * HOURS)
    await community.battery(community.a, params={"assets.battery_rate": 3, **params})

    result = await community.run()

    hidden, soc = result["hidden_fields"], result["series"]["soc"]
    assert hidden["soc_min"] == 0.1
    assert hidden["soc_max"] == params.get("assets.soc_max", 0.95)
    assert (soc[12], soc[13]) == pytest.approx((0.385, 0.10))


async def test_larger_battery_counts_for_more_of_the_state_of_charge(
    community: Community,
) -> None:
    for building in (community.a, community.b):
        community.profile(building, ProfileKind.DEMAND, 2025, [10.0] * HOURS)
    still = {"assets.cycle_limit_per_day": 0}
    await community.battery(community.a, params=still, storage_kwh=10.0)
    await community.battery(
        community.b,
        params=still
        | {"assets.soc_min": 20, "assets.soc_max": 80, "assets.initial_soc": 30},
        storage_kwh=30.0,
    )

    result = await community.run()

    hidden = result["hidden_fields"]
    assert set(result["series"]["soc"]) == {0.35}
    assert (hidden["soc_min"], hidden["soc_max"]) == (0.175, 0.8375)


async def test_transformer_limits_what_the_community_trades(
    community: Community,
) -> None:
    for building in (community.a, community.b):
        community.profile(building, ProfileKind.DEMAND, 2025, [10.0] * HOURS)
    community.profile(community.a, ProfileKind.PV, 2025, NOON_PV)
    community.profile(community.b, ProfileKind.PV, 2025, NOON_PV)
    # Without the limit 20 kW is bought at night and 10 kW is sold at noon.
    community.lec.transformer_capacity_kw = 5.0

    series = (await community.run())["series"]

    assert series["grid_import"][0] == pytest.approx(5.0)
    assert series["grid_export"][12] == pytest.approx(5.0)


async def test_run_stops_and_names_the_building_without_the_year(
    community: Community,
) -> None:
    community.profile(community.a, ProfileKind.DEMAND, 2025, [10.0] * HOURS)
    community.profile(community.b, ProfileKind.DEMAND, 2024, [10.0] * HOURS)

    with pytest.raises(ValueError, match=r"for 2025 in: B \(has 2024\)"):
        await community.run()


async def test_run_stops_on_batteries_it_cannot_use(community: Community) -> None:
    await community.battery(community.b, params={"assets.initial_soc": 5})
    with pytest.raises(ValueError, match="Battery 'Battery' of building 'B'"):
        await community.run()

    await community.battery(community.b, name="Second")
    with pytest.raises(ValueError, match="More than one in: B"):
        await community.run()


async def test_saved_network_table_wins(community: Community) -> None:
    await community.battery(community.a)
    row = {
        "name": "saved",
        "ps_limit_kw": 80,
        "ph_limit_kw": 40,
        "soc_ini_pct": 50,
        "soc_max_pct": 80,
        "soc_min_pct": 20,
        "pess_limit_kw": 5,
        "battery_capacity_kwh": 7,
        "e_cycle": 1,
        "pess_ramp_kw": 0,
        "eff_ch_pct": 95,
        "eff_dis_pct": 95,
    }
    community.lec.topologies = {"Group": [{"bus": 1, **row}, {"bus": 2, **row}]}

    result = await community.run()

    assert result["kpis"]["cap"] == 14.0
    assert result["hidden_fields"]["soc_max"] == 0.8
    used = result["hidden_fields"]["data_used"]
    assert (used["network"], used["group_limit_kw"]) == ("saved", 80.0)

    with pytest.raises(ValueError, match="Topology 'Other' has no rows"):
        await community.run(
            simulation_rows=[{"id": "1", "year": "2025", "network": "Other"}]
        )


async def test_everything_is_read_before_the_first_row_is_solved(
    community: Community, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run lets go of the environment while it solves, so it may read nothing more."""
    for year in (2024, 2025):
        for building in (community.a, community.b):
            community.profile(building, ProfileKind.DEMAND, year, [10.0] * HOURS)
    solve = lec_runner.solve_lec_dispatch
    reading: list[bool] = []

    def watched(*args: Any, **kwargs: Any) -> Any:
        reading.append(community.db.in_transaction())
        return solve(*args, **kwargs)

    monkeypatch.setattr(lec_runner, "solve_lec_dispatch", watched)
    await community.run(
        simulation_rows=[{"id": "1", "year": "2024"}, {"id": "2", "year": "2025"}],
        selected=("1", "2"),
    )

    assert reading == [False, False]
