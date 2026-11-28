import json
import shutil
from pathlib import Path

import pytest

from app.services.metalearn_aggregator_service import (
    METALEARN_DATA_ROOT,
    _relabel_schema_buildings,
    list_metalearn_buildings,
)

needs_metalearn_data = pytest.mark.skipif(
    not (METALEARN_DATA_ROOT / "metalearn_data_15").exists(),
    reason="the MetaLearn datasets are not shipped in this repo",
)


@needs_metalearn_data
def test_list_metalearn_buildings_excludes_building_main() -> None:
    names = list_metalearn_buildings("metalearn_data_15")

    # Building_main's CSV is missing 8 columns EnergySimulation requires and
    # crashes the generic loader; the reference notebook's own BUILDINGS list
    # never includes it either.
    assert "Building_main" not in names
    assert names[0] == "Building_1"
    assert "Building_16" in names
    assert len(names) == 16


def test_relabel_schema_buildings_skips_building_main() -> None:
    schema = {
        "root_directory": None,
        "buildings": {
            "Building_main": {
                "energy_simulation": "building_main.csv",
                "weather": "weather.csv",
            },
            "Building_1": {
                "energy_simulation": "building_1.csv",
                "weather": "weather.csv",
            },
            "Building_2": {
                "energy_simulation": "building_2.csv",
                "weather": "weather.csv",
            },
        },
    }
    real_names = ["Innova Main Building", "Befo Office"]

    relabeled = _relabel_schema_buildings(schema, real_names)
    relabeled_buildings = relabeled["buildings"]

    # Real names become the schema's own keys — MetaLearnEnv's exact-match
    # filter against schema['buildings'].keys() now resolves them directly.
    assert list(relabeled_buildings.keys()) == real_names
    # Positions come from Building_1, Building_2 — Building_main is skipped
    # even though it sorts first in the raw schema, since its CSV can't be
    # loaded through the generic path.
    innova = relabeled_buildings["Innova Main Building"]
    befo = relabeled_buildings["Befo Office"]
    assert innova["energy_simulation"] == "building_1.csv"
    assert befo["energy_simulation"] == "building_2.csv"
    # The original schema object is untouched.
    original_keys = list(schema["buildings"].keys())
    assert original_keys == ["Building_main", "Building_1", "Building_2"]


def test_relabel_schema_buildings_rejects_more_than_available_profiles() -> None:
    schema = {
        "buildings": {
            "Building_1": {"energy_simulation": "building_1.csv"},
        },
    }

    with pytest.raises(ValueError, match="only has 1 building"):
        _relabel_schema_buildings(schema, ["Office A", "Office B"])


def _add_legacy_citylearn_dataset(root: Path) -> None:
    """Write a minimal legacy CityLearn schema, which MetaLearnCop cannot run."""
    legacy = root / "legacy_citylearn"
    legacy.mkdir()
    (legacy / "schema.json").write_text(
        json.dumps(
            {
                "reward_function": {"type": "citylearn.reward_function.RewardFunction"},
                "buildings": {"Building_1": {"type": "citylearn.building.Building"}},
            }
        )
    )


@needs_metalearn_data
def test_list_metalearn_dataset_summaries_only_includes_compatible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import metalearn_aggregator_service as svc

    # Shipped compatible dataset plus a legacy CityLearn one side by side.
    shutil.copytree(
        svc.METALEARN_DATA_ROOT / "metalearn_data_15", tmp_path / "metalearn_data_15"
    )
    _add_legacy_citylearn_dataset(tmp_path)
    monkeypatch.setattr(svc, "METALEARN_DATA_ROOT", tmp_path)

    names = [s["name"] for s in svc.list_metalearn_dataset_summaries()]
    assert "metalearn_data_15" in names
    assert "legacy_citylearn" not in names


def test_run_metalearn_aggregator_rejects_incompatible_dataset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import metalearn_aggregator_service as svc

    _add_legacy_citylearn_dataset(tmp_path)
    monkeypatch.setattr(svc, "METALEARN_DATA_ROOT", tmp_path)

    with pytest.raises(ValueError, match="incompatible with MetaLearn"):
        svc.run_metalearn_aggregator(
            dataset_name="legacy_citylearn",
            buildings=["Office A"],
        )
