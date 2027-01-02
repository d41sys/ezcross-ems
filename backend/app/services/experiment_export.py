"""Rows of an experiment's results file."""

from __future__ import annotations

from typing import Any


def result_rows(results: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows for the CSV file: of each building when the run has them, else of the whole run."""
    rows = (
        # Runs made before the rows were built on demand have them stored.
        results.get("dataframeRows")
        or (_has_building_rows(results) and _building_rows(results))
        or results.get("forecastRows")
        or results.get("chartData")
    )
    return rows if isinstance(rows, list) else []


def _has_building_rows(results: dict[str, Any]) -> bool:
    """A MetaLearn run keeps the hours of its buildings too, but not all of these columns."""
    return bool(
        results.get("buildingChartData")
        and "day_ahead_aggregator" in (results.get("perAlgorithm") or {})
    )


def _building_rows(results: dict[str, Any]) -> list[dict[str, Any]]:
    """The hours of the whole community, then of each building, in MetaLearn's columns."""
    community = results["aggregatorChartData"]
    per_algorithm = results.get("perAlgorithm") or {}
    # The hours are those of the first algorithm that gave a result.
    first: dict[str, Any] = next(
        (run for run in per_algorithm.values() if run.get("status") != "error"), {}
    )
    shared = {
        "episode": 0,
        "episode_start_time_step": 0,
        "episode_end_time_step": len(community),
    }
    solve = {
        "optimization_status": str(first.get("status", "")).upper(),
        "optimization_objective": (results.get("metrics") or {}).get(
            "aggregator_margin_eur", 0.0
        ),
        "optimization_mip_gap": 0.0,
    }
    rows = [
        {
            **shared,
            "time_step": hour["timeStep"],
            "level": "aggregator",
            "building_index": -1,
            "building_name": "aggregator",
            **solve,
            "aggregator_energy_import": hour["substationImport"],
            "aggregator_energy_export": hour["substationExport"],
            "aggregator_net_electricity_consumption": hour["netLoad"],
            "day_ahead_net_electricity_consumption": hour["netLoad"],
        }
        for hour in community
    ]
    for index, (name, hours) in enumerate(results["buildingChartData"].items()):
        for step, (hour, whole) in enumerate(zip(hours, community, strict=True)):
            price = whole["wholesalePrice"]
            rows.append(
                {
                    **shared,
                    "time_step": step,
                    "level": "building",
                    "building_index": index,
                    "building_name": name,
                    **solve,
                    "day_ahead_electricity_pricing": price,
                    "energy_import": hour["gridImport"],
                    "energy_export": hour["gridExport"],
                    "solar_generation": hour["pv"],
                    "non_shiftable_load_electricity_consumption": hour["demand"],
                    "electrical_storage_charge": hour["batteryCharge"],
                    "electrical_storage_discharge": hour["batteryDischarge"],
                    "day_ahead_electrical_storage_soc": hour["soc"],
                    "day_ahead_electrical_storage_soe": hour["soe"],
                    "day_ahead_electrical_storage_electricity_consumption": round(
                        hour["batteryCharge"] - hour["batteryDischarge"], 4
                    ),
                    "day_ahead_net_electricity_consumption": hour["netLoad"],
                    "day_ahead_net_electricity_consumption_cost": round(
                        price * (hour["gridImport"] - hour["gridExport"]), 4
                    ),
                }
            )
    return rows
