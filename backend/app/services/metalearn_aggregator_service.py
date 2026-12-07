"""Real MetaLearn day-ahead aggregator execution.

Literally replicates ``01-day-ahead-optimization-aggregator.ipynb`` cells 1-4
against the ``metalearn`` package (``packages/metalearn``):
constructs the real ``MetaLearnEnv``, runs the real bilevel Big-M KKT
aggregator MILP (``dayahead_agent_gurobi.DayAheadAgent``) per rolling daily
episode via Gurobi, and maps the resulting per-episode DataFrame into the
DigiRES ``ExperimentResults`` contract.

Requires a Gurobi license for any non-trivial scenario. gurobipy ships a
"restricted" free license limited to small models (verified: 1 building x
24 steps solves; 3+ buildings or 96 steps requires a real license/WLS
credentials configured on the machine running this).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from metalearn.agent.dayahead_agent_gurobi import DayAheadAgent, OptimizerSettings
from metalearn.metalearn import MetaLearnEnv

from app.core.config import settings

logger = logging.getLogger(__name__)

# gurobipy discovers its license purely from the OS environment (or default
# file paths) — it does not know about DigiRES's pydantic Settings. Mirror
# whichever of GRB_LICENSE_FILE / GRB_WLS* is configured in backend/.env into
# os.environ once, before any gp.Model() is ever constructed.
if settings.GRB_LICENSE_FILE:
    os.environ.setdefault("GRB_LICENSE_FILE", settings.GRB_LICENSE_FILE)
if settings.GRB_WLSACCESSID and settings.GRB_WLSSECRET and settings.GRB_LICENSEID:
    os.environ.setdefault("GRB_WLSACCESSID", settings.GRB_WLSACCESSID)
    os.environ.setdefault("GRB_WLSSECRET", settings.GRB_WLSSECRET)
    os.environ.setdefault("GRB_LICENSEID", settings.GRB_LICENSEID)

# packages/metalearn/data/datasets, resolved from the repo root (backend/app/services
# → parents[3]). The container image copies the datasets to the same relative path.
METALEARN_DATA_ROOT = (
    Path(__file__).resolve().parents[3] / "packages" / "metalearn" / "data" / "datasets"
)


def _require_int(
    label: str,
    raw: Any,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, np.integer)):
        raise ValueError(f"{label} must be an integer, got {raw!r}")
    value = int(raw)
    if min_value is not None and value < min_value:
        raise ValueError(f"{label} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{label} must be <= {max_value}, got {value}")
    return value


def _require_finite_float(
    label: str,
    raw: Any,
    *,
    min_value: float | None = None,
    strict_min: bool = False,
) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, np.number)):
        raise ValueError(f"{label} must be a finite number, got {raw!r}")
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number, got {raw!r}")
    if min_value is not None:
        if strict_min and value <= min_value:
            raise ValueError(f"{label} must be > {min_value}, got {value}")
        if not strict_min and value < min_value:
            raise ValueError(f"{label} must be >= {min_value}, got {value}")
    return value


def _finite_or_zero(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.number)):
        return 0.0
    numeric = float(value)
    return numeric if math.isfinite(numeric) else 0.0


def _finite_1d_array(label: str, raw: Any) -> np.ndarray[Any, np.dtype[np.float64]]:
    try:
        arr = np.asarray(raw, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be numeric, got {type(raw).__name__}") from exc
    if arr.size == 0:
        raise ValueError(f"{label} must not be empty")
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError(f"{label} contains non-finite values")
    return arr


def _resolve_dataset_dir(dataset_name: str) -> Path:
    """Resolve ``dataset_name`` strictly as a direct child of ``METALEARN_DATA_ROOT``."""
    if (
        not isinstance(dataset_name, str)
        or not dataset_name
        or dataset_name in (".", "..")
        or "/" in dataset_name
        or "\\" in dataset_name
        or "\x00" in dataset_name
        or Path(dataset_name).name != dataset_name
    ):
        raise ValueError(f"Invalid MetaLearn dataset name: {dataset_name!r}")
    root = METALEARN_DATA_ROOT.resolve()
    candidate = (METALEARN_DATA_ROOT / dataset_name).resolve()
    if candidate == root or not candidate.is_relative_to(root):
        raise ValueError(f"Invalid MetaLearn dataset name: {dataset_name!r}")
    return candidate


def list_metalearn_datasets() -> list[str]:
    """Return names of MetaLearn dataset folders."""
    if not METALEARN_DATA_ROOT.is_dir():
        return []
    root = METALEARN_DATA_ROOT.resolve()
    names: list[str] = []
    for entry in METALEARN_DATA_ROOT.iterdir():
        if not entry.is_dir():
            continue
        resolved = entry.resolve()
        if resolved != root and resolved.is_relative_to(root):
            names.append(entry.name)
    return sorted(names)


def _load_schema(dataset_name: str) -> dict[str, Any]:
    dataset_dir = _resolve_dataset_dir(dataset_name)
    schema_path = dataset_dir / "schema.json"
    root = METALEARN_DATA_ROOT.resolve()
    resolved_schema = schema_path.resolve()
    if not schema_path.is_file() or not resolved_schema.is_relative_to(root):
        raise ValueError(f"Unknown MetaLearn dataset: {dataset_name!r}")
    try:
        raw_text = resolved_schema.read_text(encoding="utf-8")
        parsed: Any = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"Invalid MetaLearn schema for dataset {dataset_name!r}: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise ValueError(
            f"Invalid MetaLearn schema for dataset {dataset_name!r}: expected JSON object"
        )
    return parsed


_USABLE_BUILDING_PATTERN = re.compile(r"^Building_\d+$")


def _usable_building_names(schema: dict[str, Any]) -> list[str]:
    """Return this dataset's building keys that can actually be loaded.

    ``Building_main``'s CSV (``building_main.csv``) is missing 8 columns
    (``non_shiftable_load_predicted_1h``, ``day_ahead_net_electricity_consumption``,
    etc.) that every other building's CSV has and that
    ``metalearn.data.EnergySimulation.__init__`` requires — loading it
    through the generic multi-building path raises ``TypeError: missing 8
    required positional arguments``. The reference notebook's own
    ``BUILDINGS`` list already excludes it (only ``Building_1``..
    ``Building_16``), so this mirrors that rather than the raw schema.json
    key set.
    """
    buildings = schema.get("buildings")
    if not isinstance(buildings, dict):
        return []
    return [
        name
        for name in buildings
        if isinstance(name, str) and _USABLE_BUILDING_PATTERN.match(name)
    ]


def _is_dataset_compatible(schema: dict[str, Any]) -> bool:
    """Return True if schema contains only MetaLearn-compatible types."""
    reward_fn = schema.get("reward_function")
    if isinstance(reward_fn, dict):
        reward_type = str(reward_fn.get("type", ""))
        if reward_type.startswith("citylearn."):
            return False
    buildings = schema.get("buildings")
    if not isinstance(buildings, dict):
        return False
    for b_data in buildings.values():
        if not isinstance(b_data, dict):
            continue
        b_type = str(b_data.get("type", ""))
        if b_type.startswith("citylearn."):
            return False
        for device_val in b_data.values():
            if isinstance(device_val, dict) and "type" in device_val:
                if str(device_val["type"]).startswith("citylearn."):
                    return False
    return True


def list_metalearn_buildings(dataset_name: str) -> list[str]:
    """Return this dataset's usable building names, in file order."""
    return _usable_building_names(_load_schema(dataset_name))


def list_metalearn_dataset_summaries() -> list[dict[str, Any]]:
    """Return one summary per selectable MetaLearn dataset.

    Only folders with a ``schema.json`` that are compatible with MetaLearn
    are exposed. Auxiliary folders and unmigrated legacy CityLearn challenge
    datasets (which reference uninstalled ``citylearn.*`` packages) are skipped.
    """
    summaries: list[dict[str, Any]] = []
    for name in list_metalearn_datasets():
        schema_path = METALEARN_DATA_ROOT / name / "schema.json"
        if not schema_path.is_file():
            continue
        try:
            schema = _load_schema(name)
        except ValueError as exc:
            logger.warning("Skipping MetaLearn dataset %r: %s", name, exc)
            continue
        if not _is_dataset_compatible(schema):
            continue
        building_count = len(_usable_building_names(schema))
        if building_count == 0:
            continue
        summaries.append({"name": name, "building_count": building_count})
    return summaries


def _relabel_schema_buildings(
    schema: dict[str, Any],
    real_names: list[str],
    profile_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Return a copy of ``schema`` with canned building entries relabeled to
    ``real_names``, keeping each entry's underlying CSV data references
    untouched.

    MetaLearnEnv's ``buildings: list[str]`` kwarg is an exact-membership
    filter against ``schema['buildings'].keys()`` (see
    ``metalearn.metalearn.MetaLearnEnv._load``) — it has no notion of
    DigiRES's real building names or IDs, which live in a different
    identity space than the dataset's canned "Building_1".."Building_16"
    keys. Relabeling the schema itself — not the CSV data, which stays the
    research profiles — is what lets a real building's own name
    select one of those profiles, and makes every downstream result column
    that reports ``building_name`` (episode data, per-building charts) show
    the caller's real building name instead of the canned one.

    ``profile_map`` (real name -> canned profile name) overrides the default
    positional assignment: each real building is bound to the exact canned
    profile the user picked in the wizard. Unmapped entries keep the
    positional fallback.
    """
    if not isinstance(real_names, list) or not real_names:
        raise ValueError("buildings must be a non-empty list of building names")
    if any(not isinstance(name, str) or not name.strip() for name in real_names):
        raise ValueError("building names must be non-empty strings")
    if len(set(real_names)) != len(real_names):
        raise ValueError("building names must be unique")

    canned_names = _usable_building_names(schema)
    if len(real_names) > len(canned_names):
        raise ValueError(
            f"MetaLearn dataset only has {len(canned_names)} building "
            f"profiles; {len(real_names)} buildings were requested."
        )
    if profile_map is not None:
        if not isinstance(profile_map, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in profile_map.items()
        ):
            raise ValueError(
                "profile_map must map real building names to dataset profile names (str -> str)"
            )
    if profile_map:
        unknown = set(profile_map) - set(real_names)
        if unknown:
            raise ValueError(
                "profile_map references buildings not in 'buildings': "
                f"{sorted(unknown)}"
            )
        mapped_values = list(profile_map.values())
        if len(set(mapped_values)) != len(mapped_values):
            raise ValueError(
                "profile_map cannot assign multiple buildings to the same dataset profile"
            )
        canned_set = set(canned_names)
        for canned in mapped_values:
            if canned not in canned_set:
                raise ValueError(
                    f"profile_map references unknown dataset profile {canned!r}"
                )
        mapped_value_set = set(mapped_values)
        available_fallbacks = [c for c in canned_names if c not in mapped_value_set]
        relabeled = dict(schema)
        relabeled["buildings"] = {}
        for real_name in real_names:
            mapped = profile_map.get(real_name)
            selected = mapped if mapped is not None else available_fallbacks.pop(0)
            relabeled["buildings"][real_name] = schema["buildings"][selected]
        return relabeled
    relabeled = dict(schema)
    relabeled["buildings"] = {
        real_name: schema["buildings"][canned_name]
        for real_name, canned_name in zip(real_names, canned_names)
    }
    return relabeled


def _dt_hours(seconds_per_time_step: int) -> float:
    seconds = _require_int("seconds_per_time_step", seconds_per_time_step, min_value=1)
    return seconds / 3600.0


def _time_step_label(time_step: int, seconds_per_time_step: int) -> str:
    """HH:MM wall-clock label: timeStep 1 at 900s cadence is 00:15, not 01:00."""
    step = _require_int("time_step", time_step)
    seconds = _require_int("seconds_per_time_step", seconds_per_time_step, min_value=1)
    minutes = (step * seconds) // 60
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def run_metalearn_aggregator(
    *,
    dataset_name: str,
    buildings: list[str],
    random_seed: int = 42,
    simulation_start_time_step: int = 0,
    simulation_end_time_step: int | None = None,
    episode_time_steps: int = 96,
    seconds_per_time_step: int = 900,
    grid_nominal_power: float = 1000.0,
    time_limit: float = 200.0,
    mip_gap: float | None = None,
    max_episodes: int | None = None,
    progress_callback: Callable[[int, int], Any] | None = None,
    profile_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run the real MetaLearn bilevel aggregator over rolling daily episodes.

    Mirrors notebook cells 1-4 exactly: construct ``MetaLearnEnv``, loop
    ``env.get_max_episodes`` (bounded by ``max_episodes`` if given), call
    ``DayAheadAgent(env, settings).predict(mode="aggregator")`` per episode,
    concatenate ``agent.episode_info``.

    ``buildings`` are the caller's own building names (e.g. real DigiRES
    building names) — they are matched positionally against the dataset's
    canned building profiles via ``_relabel_schema_buildings``, not against
    the dataset's own "Building_1".."Building_16" keys. ``profile_map``
    (real name -> canned profile) overrides the positional default.
    """
    random_seed = _require_int(
        "random_seed", random_seed, min_value=0, max_value=2**32 - 1
    )
    simulation_start_time_step = _require_int(
        "simulation_start_time_step", simulation_start_time_step, min_value=0
    )
    if simulation_end_time_step is not None:
        simulation_end_time_step = _require_int(
            "simulation_end_time_step",
            simulation_end_time_step,
            min_value=simulation_start_time_step,
        )
    episode_time_steps = _require_int(
        "episode_time_steps", episode_time_steps, min_value=1
    )
    seconds_per_time_step = _require_int(
        "seconds_per_time_step", seconds_per_time_step, min_value=1
    )
    grid_nominal_power = _require_finite_float(
        "grid_nominal_power", grid_nominal_power, min_value=0.0, strict_min=True
    )
    time_limit = _require_finite_float(
        "time_limit", time_limit, min_value=0.0, strict_min=True
    )
    if mip_gap is not None:
        mip_gap = _require_finite_float("mip_gap", mip_gap, min_value=0.0)
    if max_episodes is not None:
        max_episodes = _require_int("max_episodes", max_episodes, min_value=1)

    np.random.seed(random_seed)

    dataset_dir = _resolve_dataset_dir(dataset_name)
    raw_schema = _load_schema(dataset_name)
    if not _is_dataset_compatible(raw_schema):
        raise ValueError(
            f"Dataset {dataset_name!r} is a legacy CityLearn dataset incompatible with "
            "MetaLearn. Please select 'metalearn_data' or 'metalearn_data_15'."
        )
    schema = _relabel_schema_buildings(
        raw_schema,
        buildings,
        profile_map,
    )
    root_directory = str(dataset_dir)

    env_kwargs: dict[str, Any] = dict(
        central_agent=True,
        buildings=buildings,
        simulation_start_time_step=simulation_start_time_step,
        episode_time_steps=episode_time_steps,
        seconds_per_time_step=seconds_per_time_step,
    )
    if simulation_end_time_step is not None:
        env_kwargs["simulation_end_time_step"] = simulation_end_time_step

    env = MetaLearnEnv(schema, root_directory=root_directory, **env_kwargs)

    optimizer_settings = OptimizerSettings(
        scheduling_mode="aggregator",
        time_steps=None,
        replan_frequency=episode_time_steps,
        use_forecast=True,
        time_limit=time_limit,
        mip_gap=1e-4 if mip_gap is None else mip_gap,
        verbose=False,
        grid_nominal_power=grid_nominal_power,
    )

    total_episodes = int(env.get_max_episodes)
    n_episodes = (
        min(max_episodes, total_episodes)
        if max_episodes is not None
        else total_episodes
    )

    episode_frames: list[pd.DataFrame] = []
    objectives: list[float] = []
    errors: list[str] = []
    last_solved_result: Any = None

    for episode_i in range(max(n_episodes, 0)):
        env.reset()
        agent = DayAheadAgent(env, settings=optimizer_settings)
        results = agent.predict(mode="aggregator")
        aggregator_result = results["aggregator"]
        if not aggregator_result.solved:
            errors.append(f"episode {episode_i}: {aggregator_result.status_name}")
            continue
        try:
            episode_objective = _require_finite_float(
                "aggregator objective", aggregator_result.objective
            )
        except ValueError:
            errors.append(
                f"episode {episode_i}: non-finite objective {aggregator_result.objective!r}"
            )
            continue
        last_solved_result = aggregator_result
        objectives.append(episode_objective)
        episode_frames.append(agent.episode_info)
        if progress_callback is not None:
            progress_callback(episode_i + 1, n_episodes)

    if not episode_frames or last_solved_result is None:
        raise RuntimeError(
            f"MetaLearn aggregator produced no solved episodes "
            f"({n_episodes} attempted). Errors: {errors[:5]}"
        )

    # Persist exact objective terms and bound slacks from the last solved
    # episode (representative of the reported dispatch), plus the solver
    # settings that parameterised the model.
    bounds: dict[str, dict[str, float]] = {}
    for building in env.buildings:
        storage = building.electrical_storage
        capacity = _require_finite_float(
            f"{building.name} storage capacity", storage.capacity, min_value=0.0
        )
        dod = _require_finite_float(
            f"{building.name} storage depth_of_discharge",
            storage.depth_of_discharge,
            min_value=0.0,
        )
        min_soc = max(0.0, 1.0 - dod)
        bounds[building.name] = {
            "min_soe": min_soc * capacity,
            "max_soe": capacity,
        }

    nominal = optimizer_settings.aggregator_grid_nominal_power
    if nominal is None:
        nominal = optimizer_settings.grid_nominal_power * len(buildings)
    nominal_val = _require_finite_float(
        "aggregator_grid_nominal_power", nominal, min_value=0.0
    )
    aggregator_grid_max_energy = nominal_val * _dt_hours(seconds_per_time_step)

    solver_evidence = _extract_solver_evidence(
        aggregator_result=last_solved_result,
        building_bounds=bounds,
        aggregator_grid_max_energy=aggregator_grid_max_energy,
        objectives=objectives,
    )
    solver_settings = {
        "scheduling_mode": optimizer_settings.scheduling_mode,
        "episode_time_steps": optimizer_settings.replan_frequency,
        "use_forecast": optimizer_settings.use_forecast,
        "time_limit": optimizer_settings.time_limit,
        "grid_nominal_power": optimizer_settings.grid_nominal_power,
        "aggregator_grid_nominal_power": optimizer_settings.aggregator_grid_nominal_power,
        "prosumer_retail_import_price": optimizer_settings.prosumer_retail_import_price,
        "prosumer_retail_export_price": optimizer_settings.prosumer_retail_export_price,
        "mip_gap": optimizer_settings.mip_gap,
        "random_seed": random_seed,
    }
    raw_mip_gap = last_solved_result.mip_gap
    reported_mip_gap = (
        float(raw_mip_gap)
        if raw_mip_gap is not None
        and not isinstance(raw_mip_gap, bool)
        and math.isfinite(float(raw_mip_gap))
        else None
    )
    reported_objective = _finite_or_zero(last_solved_result.objective)
    solver_status = {
        "status_name": last_solved_result.status_name,
        "objective": reported_objective,
        "mip_gap": reported_mip_gap,
    }

    episodes_df = pd.concat(episode_frames, ignore_index=True)
    payload = _build_experiment_results(
        episodes_df,
        objectives,
        errors,
        buildings,
        seconds_per_time_step,
        optimizer_settings,
    )
    payload["solverEvidence"] = solver_evidence
    payload["solverSettings"] = solver_settings
    payload["solverStatus"] = solver_status
    payload["rawOutput"] = (
        f"MetaLearn bilevel aggregator: {n_episodes} episode(s) attempted, "
        f"{len(objectives)} solved"
        + (f", {len(errors)} failed" if errors else "")
        + f". Status: {last_solved_result.status_name}"
        + (f", MIP gap {reported_mip_gap:.2e}" if reported_mip_gap is not None else "")
        + f". Objective €{reported_objective:.2f} "
        + f"({len(buildings)} building(s), {len(episodes_df)} dispatch rows)."
    )
    return payload


def _extract_solver_evidence(
    *,
    aggregator_result: Any,
    building_bounds: dict[str, dict[str, float]],
    aggregator_grid_max_energy: float,
    objectives: list[float],
) -> dict[str, Any]:
    """Persist exact objective terms and bound slacks from the solved model.

    Objective decomposition recomputes the exact ``set_aggregator_objective``
    terms per building from the stored solution variables and the price
    arrays recorded in the KKT block: ``import × (buy − DA)`` and
    ``export × (DA − sell)``. Every factor is kWh energy or EUR/kWh price,
    so each component is EUR and sums to the solver's reported objective.

    Constraint rows are exact variable-bound slacks from the solver's own
    solution: storage SoE distance to its capacity / min-SoE bounds at the
    most binding time step, and the aggregator grid import/export headroom.
    """
    aggregator_grid_max_energy = _require_finite_float(
        "aggregator_grid_max_energy", aggregator_grid_max_energy, min_value=0.0
    )
    finite_objectives = [_require_finite_float("objective", obj) for obj in objectives]
    variables = getattr(aggregator_result, "variables", None)
    if (
        not isinstance(variables, dict)
        or not isinstance(variables.get("buildings"), dict)
        or not isinstance(variables.get("aggregator_grid"), dict)
    ):
        raise ValueError(
            "aggregator_result.variables must contain 'buildings' and 'aggregator_grid' mappings"
        )

    # -- Objective decomposition (EUR, exact set_aggregator_objective terms) --
    components: dict[str, float] = {}
    per_building_terms: dict[str, dict[str, float]] = {}
    for name, block in variables["buildings"].items():
        energy_import = _finite_1d_array(
            f"{name} energy_import", block["grid"]["energy_import"]
        )
        energy_export = _finite_1d_array(
            f"{name} energy_export", block["grid"]["energy_export"]
        )
        buy = _finite_1d_array(
            f"{name} prosumer_buy_electricity_pricing",
            block["prosumer_buy_electricity_pricing"],
        )
        sell = _finite_1d_array(
            f"{name} prosumer_sell_electricity_pricing",
            block["prosumer_sell_electricity_pricing"],
        )
        da = _finite_1d_array(
            f"{name} day_ahead_electricity_pricing",
            block["day_ahead_electricity_pricing"],
        )

        import_term = float(np.sum(energy_import * (buy - da)))
        export_term = float(np.sum(energy_export * (da - sell)))
        per_building_terms[name] = {
            "import_term_eur": import_term,
            "export_term_eur": export_term,
        }
        components[f"{name} import margin"] = import_term
        components[f"{name} export margin"] = export_term

    recomputed_total = float(sum(components.values()))
    raw_objective = getattr(aggregator_result, "objective", None)
    solver_total = (
        0.0
        if raw_objective is None
        else _require_finite_float("aggregator_result.objective", raw_objective)
    )

    objective_payload = {
        "components": {k: round(v, 6) for k, v in components.items()},
        "total": round(solver_total, 6),
        "recomputed_total": round(recomputed_total, 6),
        "episodes_objective_sum": round(float(sum(finite_objectives)), 6),
    }

    # -- Constraint activity: exact variable-bound slacks (kWh) --------------
    constraints: list[dict[str, Any]] = []

    # Storage SoE slack: [min_soe, max_soe=capacity] from solver bounds, the
    # tightest margin over the horizon per building.
    for name, bounds in building_bounds.items():
        if name not in variables["buildings"]:
            raise ValueError(
                f"Building {name!r} missing from aggregator_result.variables['buildings']"
            )
        soe = _finite_1d_array(
            f"{name} electrical_storage.soe",
            variables["buildings"][name]["electrical_storage"]["soe"],
        )
        min_soe = _require_finite_float(f"{name} min_soe", bounds["min_soe"])
        max_soe = _require_finite_float(f"{name} max_soe", bounds["max_soe"])
        if min_soe > max_soe:
            raise ValueError(
                f"{name} min_soe ({min_soe}) cannot exceed max_soe ({max_soe})"
            )
        low_slack = float(np.min(soe - min_soe))
        up_slack = float(np.min(max_soe - soe))
        constraints.append(
            {
                "name": f"{name} storage min energy",
                "status": "binding" if low_slack <= 1e-6 else "active",
                "slack": round(max(low_slack, 0.0), 6),
            }
        )
        constraints.append(
            {
                "name": f"{name} storage capacity",
                "status": "binding" if up_slack <= 1e-6 else "active",
                "slack": round(max(up_slack, 0.0), 6),
            }
        )

    # Aggregator grid import/export headroom at the worst time step.
    agg_grid = variables["aggregator_grid"]
    agg_import = _finite_1d_array(
        "aggregator_grid.energy_import", agg_grid["energy_import"]
    )
    agg_export = _finite_1d_array(
        "aggregator_grid.energy_export", agg_grid["energy_export"]
    )
    import_slack = aggregator_grid_max_energy - float(np.max(agg_import))
    export_slack = aggregator_grid_max_energy - float(np.max(agg_export))
    constraints.append(
        {
            "name": "aggregator grid import limit",
            "status": "binding" if import_slack <= 1e-6 else "active",
            "slack": round(max(import_slack, 0.0), 6),
        }
    )
    constraints.append(
        {
            "name": "aggregator grid export limit",
            "status": "binding" if export_slack <= 1e-6 else "active",
            "slack": round(max(export_slack, 0.0), 6),
        }
    )

    return {
        "objective_decomposition": objective_payload,
        "constraints": constraints,
        "per_building_terms": per_building_terms,
    }


def _build_experiment_results(
    episodes_df: pd.DataFrame,
    objectives: list[float],
    errors: list[str],
    buildings: list[str],
    seconds_per_time_step: int,
    agent_settings: OptimizerSettings,
) -> dict[str, Any]:
    dt = _dt_hours(seconds_per_time_step)
    finite_objectives = [_require_finite_float("objective", obj) for obj in objectives]
    required_cols = {
        "level",
        "time_step",
        "aggregator_energy_import",
        "aggregator_energy_export",
        "building_name",
        "solar_generation",
        "non_shiftable_load_electricity_consumption",
        "day_ahead_electricity_pricing",
        "day_ahead_electrical_storage_soc",
        "energy_import",
        "energy_export",
        "electrical_storage_charge",
        "electrical_storage_discharge",
    }
    missing_cols = required_cols - set(episodes_df.columns)
    if missing_cols:
        raise ValueError(
            f"MetaLearn episodes_df is missing required column(s): {sorted(missing_cols)}"
        )

    agg_rows = episodes_df[episodes_df["level"] == "aggregator"]
    bld_rows = episodes_df[episodes_df["level"] == "building"]

    agg_import_energy = agg_rows["aggregator_energy_import"].to_numpy(dtype=float)
    agg_import_energy = np.where(np.isfinite(agg_import_energy), agg_import_energy, 0.0)
    agg_export_energy = agg_rows["aggregator_energy_export"].to_numpy(dtype=float)
    agg_export_energy = np.where(np.isfinite(agg_export_energy), agg_export_energy, 0.0)
    agg_import_kw = agg_import_energy / dt
    agg_export_kw = agg_export_energy / dt

    grid_import_kwh = float(np.sum(agg_import_energy))
    grid_export_kwh = float(np.sum(agg_export_energy))
    pv_series = bld_rows["solar_generation"].to_numpy(dtype=float)
    pv_total_kwh = float(np.sum(np.where(np.isfinite(pv_series), pv_series, 0.0)))
    demand_series = bld_rows["non_shiftable_load_electricity_consumption"].to_numpy(
        dtype=float
    )
    demand_total_kwh = float(
        np.sum(np.where(np.isfinite(demand_series), demand_series, 0.0))
    )

    self_sufficiency_pct = (
        float(
            np.clip(
                100.0 * (demand_total_kwh - grid_import_kwh) / demand_total_kwh,
                0.0,
                100.0,
            )
        )
        if demand_total_kwh > 0
        else 0.0
    )
    self_consumption_pct = (
        float(
            np.clip(100.0 * (pv_total_kwh - grid_export_kwh) / pv_total_kwh, 0.0, 100.0)
        )
        if pv_total_kwh > 0
        else 0.0
    )

    # No-coordination, no-storage baseline peak: each building imports
    # max(0, demand - pv) independently, summed across buildings per step.
    no_storage_peak_kw = 0.0
    if not bld_rows.empty:
        pivot_demand = bld_rows.pivot_table(
            index="time_step",
            columns="building_name",
            values="non_shiftable_load_electricity_consumption",
            aggfunc="first",
        )
        pivot_pv = bld_rows.pivot_table(
            index="time_step",
            columns="building_name",
            values="solar_generation",
            aggfunc="first",
        )
        net_uncoordinated = (pivot_demand - pivot_pv).to_numpy(dtype=float)
        net_uncoordinated = np.where(
            np.isfinite(net_uncoordinated), net_uncoordinated, 0.0
        )
        uncoordinated_import_kw = np.maximum(0.0, net_uncoordinated) / dt
        no_storage_peak_kw = (
            float(uncoordinated_import_kw.sum(axis=1).max())
            if uncoordinated_import_kw.size
            else 0.0
        )

    peak_import_kw = float(agg_import_kw.max()) if agg_import_kw.size else 0.0
    peak_reduction_pct = (
        (no_storage_peak_kw - peak_import_kw) / no_storage_peak_kw * 100.0
        if no_storage_peak_kw > 0
        else 0.0
    )

    aggregator_margin_eur = float(sum(finite_objectives))

    metrics: dict[str, float] = {
        "aggregator_margin_eur": round(aggregator_margin_eur, 4),
        "grid_import_kwh": round(grid_import_kwh, 4),
        "grid_export_kwh": round(grid_export_kwh, 4),
        "pv_generation_kwh": round(pv_total_kwh, 4),
        "self_sufficiency_pct": round(self_sufficiency_pct, 2),
        "self_consumption_pct": round(self_consumption_pct, 2),
        "peak_import_kw": round(peak_import_kw, 4),
        "peak_reduction_pct": round(peak_reduction_pct, 2),
        # cost_saving mapped to the aggregator's own reported objective — the
        # reference model has no bill-baseline/prosumer-bill concept (unlike
        # the scipy day_ahead_aggregator engine), so those KPIs are not
        # applicable here and are intentionally omitted rather than faked.
        "cost_saving": round(aggregator_margin_eur, 4),
    }

    # Retail prosumer prices mirror the agent's derivation: DA ± retail adder
    # (see DayAheadAgent._prepare: buy = clip(DA + retail_import), sell = clip(DA − retail_export)).
    retail_imp_price = _require_finite_float(
        "prosumer_retail_import_price", agent_settings.prosumer_retail_import_price
    )
    retail_exp_price = _require_finite_float(
        "prosumer_retail_export_price", agent_settings.prosumer_retail_export_price
    )
    da_prices = bld_rows.groupby("time_step", sort=True)[
        "day_ahead_electricity_pricing"
    ].first()
    da_by_step = agg_rows["time_step"].map(da_prices).to_numpy(dtype=float)
    da_by_step = np.where(np.isfinite(da_by_step), da_by_step, 0.0)

    aggregator_chart_data = [
        {
            "t": _time_step_label(int(row.time_step), seconds_per_time_step),
            "timeStep": int(row.time_step),
            "substationImport": round(float(agg_import_kw[i]), 4),
            "substationExport": round(float(agg_export_kw[i]), 4),
            "netLoad": round(float(agg_import_kw[i] - agg_export_kw[i]), 4),
            "wholesalePrice": round(float(da_by_step[i]), 4),
            "retailTariffImp": round(float(da_by_step[i]) + retail_imp_price, 4),
            "retailTariffExp": round(float(da_by_step[i]) - retail_exp_price, 4),
        }
        for i, row in enumerate(agg_rows.itertuples())
    ]

    building_chart_data: dict[str, list[dict[str, Any]]] = {}
    for name, group in bld_rows.groupby("building_name", sort=False):
        group = group.sort_values("time_step")
        soc = group["day_ahead_electrical_storage_soc"].to_numpy(dtype=float)
        building_chart_data[str(name)] = [
            {
                "t": _time_step_label(int(ts), seconds_per_time_step),
                "timeStep": int(ts),
                "demand": round(_finite_or_zero(dem), 4),
                "pv": round(_finite_or_zero(pv), 4),
                "gridImport": round(_finite_or_zero(imp) / dt, 4),
                "gridExport": round(_finite_or_zero(exp) / dt, 4),
                "batteryCharge": round(_finite_or_zero(ch) / dt, 4),
                "batteryDischarge": round(_finite_or_zero(dis) / dt, 4),
                "soc": round(float(s) * 100.0, 2) if np.isfinite(s) else None,
                "netLoad": round((_finite_or_zero(imp) - _finite_or_zero(exp)) / dt, 4),
            }
            for ts, dem, pv, imp, exp, ch, dis, s in zip(
                group["time_step"],
                group["non_shiftable_load_electricity_consumption"],
                group["solar_generation"],
                group["energy_import"],
                group["energy_export"],
                group["electrical_storage_charge"],
                group["electrical_storage_discharge"],
                soc,
                strict=True,
            )
        ]

    return {
        "metrics": metrics,
        "chartData": aggregator_chart_data,
        "aggregatorChartData": aggregator_chart_data,
        "buildingChartData": building_chart_data,
        "buildingNames": buildings,
        "perAlgorithm": {
            "metalearn_gurobi_aggregator": {
                "status": "optimal" if not errors else "feasible",
                "kpis": metrics,
                "solver": "gurobi",
            }
        },
        "rawOutput": (
            f"MetaLearn bilevel aggregator: {len(finite_objectives)} episode(s) solved"
            + (f", {len(errors)} failed" if errors else "")
        ),
    }
