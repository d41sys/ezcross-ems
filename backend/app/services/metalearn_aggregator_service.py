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
import os
import re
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


def list_metalearn_datasets() -> list[str]:
    """Return names of MetaLearn dataset folders."""
    if not METALEARN_DATA_ROOT.exists():
        return []
    return sorted(p.name for p in METALEARN_DATA_ROOT.iterdir() if p.is_dir())


def _load_schema(dataset_name: str) -> dict[str, Any]:
    schema_path = METALEARN_DATA_ROOT / dataset_name / "schema.json"
    if not schema_path.exists():
        raise ValueError(f"Unknown MetaLearn dataset: {dataset_name!r}")
    schema: dict[str, Any] = json.loads(schema_path.read_text())
    return schema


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
    return [
        name
        for name in schema.get("buildings", {})
        if _USABLE_BUILDING_PATTERN.match(name)
    ]


def _is_dataset_compatible(schema: dict[str, Any]) -> bool:
    """Return True if schema contains only MetaLearn-compatible types."""
    reward_type = str(schema.get("reward_function", {}).get("type", ""))
    if reward_type.startswith("citylearn."):
        return False
    for b_data in schema.get("buildings", {}).values():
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
        if not schema_path.exists():
            continue
        schema = _load_schema(name)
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
    canned_names = _usable_building_names(schema)
    if len(real_names) > len(canned_names):
        raise ValueError(
            f"MetaLearn dataset only has {len(canned_names)} building "
            f"profiles; {len(real_names)} buildings were requested."
        )
    if profile_map:
        unknown = set(profile_map) - set(real_names)
        if unknown:
            raise ValueError(
                "profile_map references buildings not in 'buildings': "
                f"{sorted(unknown)}"
            )
        missing = [name for name in real_names if name not in profile_map]
        fallback = canned_names[len(real_names) - len(missing) :] if missing else []
        relabeled = dict(schema)
        relabeled["buildings"] = {}
        used: set[str] = set()
        for real_name in real_names:
            canned = profile_map.get(real_name)
            if canned is None:
                canned = next(
                    (
                        c
                        for c in canned_names
                        if c not in used and c not in set(profile_map.values())
                    ),
                    fallback.pop(0),
                )
            if canned not in schema["buildings"]:
                raise ValueError(
                    f"profile_map references unknown dataset profile {canned!r}"
                )
            used.add(canned)
            relabeled["buildings"][real_name] = schema["buildings"][canned]
        return relabeled
    relabeled = dict(schema)
    relabeled["buildings"] = {
        real_name: schema["buildings"][canned_name]
        for real_name, canned_name in zip(real_names, canned_names)
    }
    return relabeled


def _dt_hours(seconds_per_time_step: int) -> float:
    return seconds_per_time_step / 3600.0


def _time_step_label(time_step: int, seconds_per_time_step: int) -> str:
    """HH:MM wall-clock label: timeStep 1 at 900s cadence is 00:15, not 01:00."""
    minutes = (time_step * seconds_per_time_step) // 60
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
    progress_callback: Any = None,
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
    np.random.seed(random_seed)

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
    root_directory = str(METALEARN_DATA_ROOT / dataset_name)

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

    settings = OptimizerSettings(
        scheduling_mode="aggregator",
        time_steps=None,
        replan_frequency=episode_time_steps,
        use_forecast=True,
        time_limit=time_limit,
        mip_gap=1e-4 if mip_gap is None else mip_gap,
        verbose=False,
        grid_nominal_power=grid_nominal_power,
    )

    total_episodes = env.get_max_episodes
    n_episodes = min(max_episodes, total_episodes) if max_episodes else total_episodes

    episode_frames: list[pd.DataFrame] = []
    objectives: list[float] = []
    errors: list[str] = []

    for episode_i in range(n_episodes):
        env.reset()
        agent = DayAheadAgent(env, settings=settings)
        results = agent.predict(mode="aggregator")
        aggregator_result = results["aggregator"]
        if not aggregator_result.solved:
            errors.append(f"episode {episode_i}: {aggregator_result.status_name}")
            continue
        objectives.append(float(aggregator_result.objective))
        episode_frames.append(agent.episode_info)
        if progress_callback is not None:
            progress_callback(episode_i + 1, n_episodes)

    if not episode_frames:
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
        min_soc = 1.0 - storage.depth_of_discharge
        bounds[building.name] = {
            "min_soe": min_soc * storage.capacity,
            "max_soe": storage.capacity,
        }

    nominal = settings.aggregator_grid_nominal_power
    if nominal is None:
        nominal = settings.grid_nominal_power * len(buildings)
    aggregator_grid_max_energy = nominal * _dt_hours(seconds_per_time_step)

    solver_evidence = _extract_solver_evidence(
        aggregator_result=aggregator_result,
        building_bounds=bounds,
        aggregator_grid_max_energy=aggregator_grid_max_energy,
        objectives=objectives,
    )
    solver_settings = {
        "scheduling_mode": settings.scheduling_mode,
        "episode_time_steps": settings.replan_frequency,
        "use_forecast": settings.use_forecast,
        "time_limit": settings.time_limit,
        "grid_nominal_power": settings.grid_nominal_power,
        "aggregator_grid_nominal_power": settings.aggregator_grid_nominal_power,
        "prosumer_retail_import_price": settings.prosumer_retail_import_price,
        "prosumer_retail_export_price": settings.prosumer_retail_export_price,
        "mip_gap": settings.mip_gap,
        "random_seed": random_seed,
    }
    solver_status = {
        "status_name": aggregator_result.status_name,
        "objective": float(aggregator_result.objective or 0.0),
        "mip_gap": (
            float(aggregator_result.mip_gap)
            if aggregator_result.mip_gap is not None
            else None
        ),
    }

    episodes_df = pd.concat(episode_frames, ignore_index=True)
    payload = _build_experiment_results(
        episodes_df, objectives, errors, buildings, seconds_per_time_step, settings
    )
    payload["solverEvidence"] = solver_evidence
    payload["solverSettings"] = solver_settings
    payload["solverStatus"] = solver_status
    payload["rawOutput"] = (
        f"MetaLearn bilevel aggregator: {n_episodes} episode(s) attempted, "
        f"{len(objectives)} solved"
        + (f", {len(errors)} failed" if errors else "")
        + f". Status: {aggregator_result.status_name}"
        + (
            f", MIP gap {aggregator_result.mip_gap:.2e}"
            if aggregator_result.mip_gap is not None
            else ""
        )
        + f". Objective €{float(aggregator_result.objective or 0.0):.2f} "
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
    variables = aggregator_result.variables

    # -- Objective decomposition (EUR, exact set_aggregator_objective terms) --
    components: dict[str, float] = {}
    per_building_terms: dict[str, dict[str, float]] = {}
    for name, block in variables["buildings"].items():
        energy_import = np.asarray(block["grid"]["energy_import"], dtype=float)
        energy_export = np.asarray(block["grid"]["energy_export"], dtype=float)
        buy = np.asarray(block["prosumer_buy_electricity_pricing"], dtype=float)
        sell = np.asarray(block["prosumer_sell_electricity_pricing"], dtype=float)
        da = np.asarray(block["day_ahead_electricity_pricing"], dtype=float)

        import_term = float(np.sum(energy_import * (buy - da)))
        export_term = float(np.sum(energy_export * (da - sell)))
        per_building_terms[name] = {
            "import_term_eur": import_term,
            "export_term_eur": export_term,
        }
        components[f"{name} import margin"] = import_term
        components[f"{name} export margin"] = export_term

    recomputed_total = float(sum(components.values()))
    solver_total = float(aggregator_result.objective or 0.0)

    objective_payload = {
        "components": {k: round(v, 6) for k, v in components.items()},
        "total": round(solver_total, 6),
        "recomputed_total": round(recomputed_total, 6),
        "episodes_objective_sum": round(float(sum(objectives)), 6),
    }

    # -- Constraint activity: exact variable-bound slacks (kWh) --------------
    constraints: list[dict[str, Any]] = []

    # Storage SoE slack: [min_soe, max_soe=capacity] from solver bounds, the
    # tightest margin over the horizon per building.
    for name, bounds in building_bounds.items():
        soe = np.asarray(
            variables["buildings"][name]["electrical_storage"]["soe"],
            dtype=float,
        )
        min_soe = bounds["min_soe"]
        max_soe = bounds["max_soe"]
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
    agg_import = np.asarray(agg_grid["energy_import"], dtype=float)
    agg_export = np.asarray(agg_grid["energy_export"], dtype=float)
    constraints.append(
        {
            "name": "aggregator grid import limit",
            "status": "binding"
            if aggregator_grid_max_energy - float(np.max(agg_import)) <= 1e-6
            else "active",
            "slack": round(
                max(aggregator_grid_max_energy - float(np.max(agg_import)), 0.0), 6
            ),
        }
    )
    constraints.append(
        {
            "name": "aggregator grid export limit",
            "status": "binding"
            if aggregator_grid_max_energy - float(np.max(agg_export)) <= 1e-6
            else "active",
            "slack": round(
                max(aggregator_grid_max_energy - float(np.max(agg_export)), 0.0), 6
            ),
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

    agg_rows = episodes_df[episodes_df["level"] == "aggregator"]
    bld_rows = episodes_df[episodes_df["level"] == "building"]

    agg_import_kw = agg_rows["aggregator_energy_import"].to_numpy() / dt
    agg_export_kw = agg_rows["aggregator_energy_export"].to_numpy() / dt

    grid_import_kwh = float(agg_rows["aggregator_energy_import"].sum())
    grid_export_kwh = float(agg_rows["aggregator_energy_export"].sum())
    pv_total_kwh = float(bld_rows["solar_generation"].sum())
    demand_total_kwh = float(
        bld_rows["non_shiftable_load_electricity_consumption"].sum()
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
        uncoordinated_import_kw = (
            np.maximum(0.0, (pivot_demand - pivot_pv).to_numpy()) / dt
        )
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

    aggregator_margin_eur = float(sum(objectives))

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
    retail_imp_price = float(agent_settings.prosumer_retail_import_price)
    retail_exp_price = float(agent_settings.prosumer_retail_export_price)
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
        soc = group["day_ahead_electrical_storage_soc"].to_numpy()
        building_chart_data[str(name)] = [
            {
                "t": _time_step_label(int(ts), seconds_per_time_step),
                "timeStep": int(ts),
                "demand": round(float(dem), 4),
                "pv": round(float(pv), 4),
                "gridImport": round(float(imp) / dt, 4),
                "gridExport": round(float(exp) / dt, 4),
                "batteryCharge": round(float(ch) / dt, 4),
                "batteryDischarge": round(float(dis) / dt, 4),
                "soc": round(float(s) * 100.0, 2) if not np.isnan(s) else None,
                "netLoad": round((float(imp) - float(exp)) / dt, 4),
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
            f"MetaLearn bilevel aggregator: {len(objectives)} episode(s) solved"
            + (f", {len(errors)} failed" if errors else "")
        ),
    }
