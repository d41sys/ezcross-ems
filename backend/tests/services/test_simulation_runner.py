from types import SimpleNamespace

import pytest

from app.models.enums import AssetType
from app.services.asset_parameters import (
    AssetSizeError,
    columns_from_parameters,
    shares_as_fractions,
)
from app.services.simulation_runner import (
    _build_asset_specs,
    _build_district_building_inputs,
)

# What the building panel saves for a battery.
_PANEL_BATTERY = {
    "assets.soc_min": 1,
    "assets.soc_max": 90,
    "assets.initial_soc": 49,
    "assets.end_soc": 50,
    "assets.charge_efficiency": 96,
    "assets.discharge_efficiency": 94,
    "assets.cycle_limit_per_day": 2,
}


def test_battery_saved_in_the_panel_can_be_simulated() -> None:
    asset = SimpleNamespace(
        id=25,
        building_id=1,
        asset_type=AssetType.BATTERY,
        capacity_kw=100.0,
        storage_kwh=200.0,
    )
    building = SimpleNamespace(
        id=1,
        name="Office",
        building_type="OFFICE",
        floor_area_m2=200.0,
        latitude=52.0,
    )
    configs = {25: shares_as_fractions(_PANEL_BATTERY)}

    (spec,) = _build_asset_specs([asset], 1.0, configs)
    assert (spec.soc_min, spec.soc_max) == (0.01, 0.9)
    assert (spec.charge_efficiency, spec.discharge_efficiency) == (0.96, 0.94)

    (inputs,) = _build_district_building_inputs(
        buildings=[building],
        all_assets=[asset],
        asset_config_maps=configs,
        bess_factor=1.0,
        pv_p50=[0.0] * 24,
        country="NL",
        hourly_temps=[15.0] * 24,
        horizon_hours=24,
    )
    assert inputs["battery"]["soc_initial"] == 0.49
    assert inputs["battery"]["max_cycles_per_day"] == 2


@pytest.mark.parametrize(
    ("saved", "read"),
    [
        ({"assets.soc_min": 0.1, "assets.soc_max": 1.0}, (0.1, 1.0)),
        ({"assets.soc_min": 1, "assets.soc_max": 100}, (0.01, 1.0)),
        ({"assets.soc_min": 1}, (0.01, None)),
        ({"assets.soc_min": 0}, (0, None)),
    ],
)
def test_shares_are_read_in_the_unit_they_were_saved_in(
    saved: dict[str, float], read: tuple[float | None, float | None]
) -> None:
    fractions = shares_as_fractions(saved)
    assert (fractions["assets.soc_min"], fractions.get("assets.soc_max")) == read


@pytest.mark.parametrize(
    ("asset_type", "efficiency", "column"),
    [
        (AssetType.HEAT_PUMP, 3.5, 0.35),
        (AssetType.HEAT_PUMP, 0.35, 0.35),
        (AssetType.BOILER, 90, 0.9),
        (AssetType.BOILER, 100, 1.0),
    ],
)
def test_efficiency_is_kept_as_a_fraction(
    asset_type: AssetType, efficiency: float, column: float
) -> None:
    columns = columns_from_parameters(asset_type, {"assets.efficiency": efficiency})
    assert columns == {"efficiency": pytest.approx(column)}


def test_efficiency_above_what_the_column_holds_is_refused() -> None:
    with pytest.raises(AssetSizeError, match="at most 100"):
        columns_from_parameters(AssetType.BOILER, {"assets.efficiency": 140})


def test_build_asset_specs_respects_zero_asset_config_overrides() -> None:
    asset = SimpleNamespace(
        id=1,
        asset_type=AssetType.BATTERY,
        capacity_kw=10.0,
        storage_kwh=20.0,
    )

    specs = _build_asset_specs(
        [asset],
        bess_factor=1.0,
        asset_configs={
            1: {
                "assets.soc_min": 0.0,
            },
        },
    )

    assert len(specs) == 1
    assert specs[0].soc_min == pytest.approx(0.0)
