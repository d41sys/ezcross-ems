"""Point the metadata of a copied environment at the copy's own rows and files.

Metadata names buildings and energy communities by database id, in number fields and
inside diagram node ids such as ``e-tap-bldg-12``. Only those fields change: names,
labels and notes stay as the user typed them, also when they look like an id.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from pathlib import PurePath
from typing import Any

_NODE_ID = re.compile(r"\b(building|bldg|tap|lec)-(\d+)\b")

# Numbers that belong to the results of the original.
_RESULT_KEYS = frozenset({"troef_results"})
_RUN_KEYS = frozenset({"runId", "jobId"})

_CANVAS_MAPS = (
    "buildingNodePositions",
    "building_node_positions",
    "nodePositions",
    "node_positions",
    "nodeSizes",
)
_NODE_FILES = (
    "demand_profile_file_path",
    "pv_file_path",
    "building_parameter_file_path",
)
_CANVAS_LISTS = ("deletedEdgeIds", "deletedNodeIds", "dismissed_suggestions")


def _number(value: Any, ids: Mapping[int, int]) -> Any:
    """Renumber an id stored as a number or as digits; keep everything else."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return ids.get(value, value)
    if isinstance(value, str) and value.isdecimal():
        return str(ids.get(int(value), value))
    return value


def _changed(value: Any, changes: Mapping[str, Callable[[Any], Any]]) -> Any:
    """Copy an object with ``changes`` applied to the fields that it has."""
    if not isinstance(value, dict):
        return value
    return {
        key: changes[key](item) if key in changes else item
        for key, item in value.items()
    }


def _each(value: Any, change: Callable[[Any], Any]) -> Any:
    return [change(item) for item in value] if isinstance(value, list) else value


def _every(value: Any, change: Callable[[Any], Any]) -> Any:
    if not isinstance(value, dict):
        return value
    return {key: change(item) for key, item in value.items()}


def renumber_metadata(
    metadata: dict[str, Any],
    *,
    buildings: Mapping[int, int],
    lecs: Mapping[int, int],
    files: Mapping[str, str],
) -> dict[str, Any]:
    """Return the metadata of the copy; ``metadata`` is left as it is.

    ``buildings`` and ``lecs`` lead from the original's ids to the copy's. ``files``
    leads from the name of a stored file to where the copy keeps its own. An id that is
    not in them, of a building deleted earlier, stays.
    """

    def building(value: Any) -> Any:
        return _number(value, buildings)

    def lec(value: Any) -> Any:
        return _number(value, lecs)

    def node(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        if value.isdecimal():
            return building(value)
        return _NODE_ID.sub(
            lambda found: (
                f"{found[1]}-{(lec if found[1] == 'lec' else building)(found[2])}"
            ),
            value,
        )

    def target(value: Any, kind_key: str, id_key: str) -> Any:
        kind = value.get(kind_key) if isinstance(value, dict) else None
        change = {"building": building, "community": lec}.get(str(kind))
        return _changed(value, {id_key: change}) if change else value

    def file_path(value: Any) -> Any:
        return (
            files.get(PurePath(value).name, value) if isinstance(value, str) else value
        )

    def stored_file(value: Any) -> Any:
        return _changed(value, {"filePath": file_path})

    def building_diagram(value: Any) -> Any:
        return _changed(
            value,
            {"nodeStates": lambda states: _every(states, node_state)},
        )

    def node_state(state: Any) -> Any:
        return _changed(state, dict.fromkeys(_NODE_FILES, file_path))

    def simulation_row(row: Any) -> Any:
        return _changed(
            target(row, "scopeKind", "scopeId"),
            {
                "buildingId": building,
                "building_id": building,
                "lec_id": lec,
                "status": lambda _: "pending",
            },
        )

    def canvas(value: Any) -> Any:
        ends = {"id": node, "source": node, "target": node}
        return _changed(
            value,
            {
                **dict.fromkeys(
                    _CANVAS_MAPS,
                    lambda places: (
                        {node(key): place for key, place in places.items()}
                        if isinstance(places, dict)
                        else places
                    ),
                ),
                **dict.fromkeys(_CANVAS_LISTS, lambda ids: _each(ids, node)),
                "customEdges": lambda edges: _each(
                    edges, lambda edge: _changed(edge, ends)
                ),
                "annotations": lambda notes: _each(
                    notes,
                    lambda note: _changed(note, {"source": node, "target": node}),
                ),
                "expandedBuildingId": building,
            },
        )

    def without_run(value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        return {key: item for key, item in value.items() if key not in _RUN_KEYS}

    kept = {key: item for key, item in metadata.items() if key not in _RESULT_KEYS}
    copied: dict[str, Any] = _changed(
        kept,
        {
            "canvas_state": building_diagram,
            "grid_canvas_state": canvas,
            "simulation_rows": lambda rows: _each(rows, simulation_row),
            "scope": lambda scope: _changed(
                target(scope, "kind", "id"),
                {"buildingIds": lambda ids: _each(ids, building)},
            ),
            "lec_id": lec,
            "lec_profile": lambda profile: _changed(
                profile, {"building_ids": lambda ids: _each(ids, building)}
            ),
            "building_info": lambda info: _changed(
                info, {"groupBuildingId": building, "parameterFilePath": file_path}
            ),
            "uploaded_files": lambda records: _each(records, stored_file),
            "asset_files": lambda entries: _every(entries, stored_file),
            "visualization_run": without_run,
        },
    )
    return copied
