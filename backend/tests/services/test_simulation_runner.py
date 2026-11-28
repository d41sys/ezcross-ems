from types import SimpleNamespace

import pytest

from app.models.enums import AssetType
from app.services.simulation_runner import _build_asset_specs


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
