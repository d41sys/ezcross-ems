"""Compare the two copies of MILP, MPC, QMIX and rule-based on one reference site.

Copy A: backend/app/services/optimization/algorithms/   (ProblemInputs -> Solution)
Copy B: packages/ezcross-engine/ezcross_engine/algorithms/ (Scenario -> Solution)

The script builds one reference site (one building, PV, battery, load, day-ahead
prices, 24 hourly steps, fixed seed), writes the inputs to JSON, maps them into
each copy's interface, runs every copy and writes the raw results to JSON.
It never edits algorithm code and never trains a model: a copy that cannot
produce a schedule is recorded with its real error or the reason it was skipped.

Run from the repo root, using the backend environment (it has scipy, torch,
gymnasium and the editable ezcross-engine install):

    uv run --project backend python scripts/compare_algorithm_copies.py
"""

from __future__ import annotations

import difflib
import json
import re
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

REPO = Path(__file__).resolve().parent.parent
OUT_DIR = REPO / "docs" / "research" / "platform" / "data" / "algorithm-copies"
sys.path.insert(0, str(REPO / "backend"))

COPY_A = REPO / "backend/app/services/optimization/algorithms"
COPY_B = REPO / "packages/ezcross-engine/ezcross_engine/algorithms"
ALGORITHMS = ("rule_based", "milp", "mpc", "qmix")
SEED = 236
RUNS = 5
MATCHED_CYCLE_LIMIT = 100.0  # cycles/day; effectively no limit
TOL = 1e-6  # kW; used by the script's own schedule checks

# Test files that exercise each copy (counted by `def test_`).
TESTS_A = {a: [f"backend/tests/services/optimization/test_{a}.py"] for a in ALGORITHMS}
TESTS_B = {
    "rule_based": [
        "packages/ezcross-engine/tests/test_algorithms.py",
        "packages/ezcross-engine/tests/test_engine.py",
    ],
    "milp": ["packages/ezcross-engine/tests/test_milp.py"],
    "mpc": [],
    "qmix": [
        "packages/ezcross-engine/tests/test_qmix.py",
        "packages/ezcross-engine/tests/test_qmix_env.py",
    ],
}


# --------------------------------------------------------------------------- site


def build_site() -> dict[str, Any]:
    """One building: PV, 10 kWh / 5 kW battery, load and day-ahead prices (24 h)."""
    rng = np.random.default_rng(SEED)
    hours = np.arange(24)
    pv = 8.0 * np.clip(np.sin((hours - 6) / 12 * np.pi), 0.0, None) ** 1.5
    pv = pv * rng.uniform(0.9, 1.1, 24)
    load = (
        2.5
        + 1.5 * np.exp(-0.5 * ((hours - 8) / 1.5) ** 2)
        + 2.5 * np.exp(-0.5 * ((hours - 19) / 2.0) ** 2)
    ) * rng.uniform(0.95, 1.05, 24)
    spot = (
        0.10
        + 0.04 * np.exp(-0.5 * ((hours - 8) / 1.5) ** 2)
        + 0.12 * np.exp(-0.5 * ((hours - 19) / 2.0) ** 2)
        - 0.05 * np.exp(-0.5 * ((hours - 13) / 2.5) ** 2)
    ) + rng.normal(0.0, 0.005, 24)
    return {
        "seed": SEED,
        "horizon_hours": 24,
        "time_step_hours": 1.0,
        "units": {
            "pv_kw": "kW",
            "load_kw": "kW",
            "import_price_eur_per_kwh": "EUR/kWh",
            "export_price_eur_per_kwh": "EUR/kWh",
        },
        "pv_kw": [round(float(v), 4) for v in pv],
        "load_kw": [round(float(v), 4) for v in load],
        "import_price_eur_per_kwh": [round(float(v) + 0.08, 4) for v in spot],
        "export_price_eur_per_kwh": [round(float(v), 4) for v in spot],
        "battery": {
            "capacity_kwh": 10.0,
            "max_charge_kw": 5.0,
            "max_discharge_kw": 5.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_initial": 0.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
        },
        "grid_limit_kw": 25.0,
    }


# ------------------------------------------------------------------- input mapping


def to_copy_a_inputs(site: dict[str, Any]) -> Any:
    """Site -> backend ProblemInputs (hourly lists; battery as an AssetSpec)."""
    from app.services.optimization.schemas import (
        AssetSpec,
        ProblemInputs,
        TariffSchedule,
    )

    b = site["battery"]
    return ProblemInputs(
        environment_id=1,
        horizon_hours=site["horizon_hours"],
        pv_forecast_p50=site["pv_kw"],
        demand_forecast=site["load_kw"],
        assets=[
            AssetSpec(
                asset_id=1,
                asset_type="BATTERY",
                capacity_kw=b["max_charge_kw"],  # one power rating for both ways
                capacity_kwh=b["capacity_kwh"],
                soc_min=b["soc_min"],
                soc_max=b["soc_max"],
                charge_efficiency=b["charge_efficiency"],
                discharge_efficiency=b["discharge_efficiency"],
            )
        ],
        tariffs=TariffSchedule(
            import_prices=site["import_price_eur_per_kwh"],
            export_prices=site["export_price_eur_per_kwh"],
        ),
        grid_limit_kw=site["grid_limit_kw"],
    )


def to_copy_b_scenario(
    site: dict[str, Any], overrides: dict[str, float] | None = None
) -> Any:
    """Site -> ezcross-engine Scenario (TimeSeries with 60 min cadence).

    `overrides` uses the engine's own Scenario.overrides keys (e.g. soc_last).
    """
    from ezcross_engine import Building, District, ForecastBundle, Scenario
    from ezcross_engine.data import EnergyProfile
    from ezcross_engine.devices import Battery
    from ezcross_engine.timeseries import TimeSeries

    start = datetime(2025, 1, 1)
    stamps = tuple(start + timedelta(hours=i) for i in range(site["horizon_hours"]))

    def series(kind: str, values: list[float], unit: str) -> TimeSeries:
        return TimeSeries(
            timestamps=stamps,
            values=tuple(values),
            unit=unit,
            cadence_minutes=60,
            kind=kind,
        )

    b = site["battery"]
    building = Building(
        name="reference-building",
        energy_profile=EnergyProfile(values=tuple(site["load_kw"])),
        battery=Battery(
            name="battery",
            capacity_kwh=b["capacity_kwh"],
            max_charge_kw=b["max_charge_kw"],
            max_discharge_kw=b["max_discharge_kw"],
            soc_min=b["soc_min"],
            soc_max=b["soc_max"],
            soc_initial=b["soc_initial"],
            charge_efficiency=b["charge_efficiency"],
            discharge_efficiency=b["discharge_efficiency"],
        ),
    )
    district = District(
        name="reference-district",
        buildings=(building,),
        grid_limit_kw=site["grid_limit_kw"],
        horizon_hours=site["horizon_hours"],
    )
    forecasts = ForecastBundle(
        demand=series("electric_demand", site["load_kw"], "kW"),
        pv=series("pv_generation", site["pv_kw"], "kW"),
        price=series("price", site["import_price_eur_per_kwh"], "EUR/kWh"),
        pricing_export=series(
            "pricing_export", site["export_price_eur_per_kwh"], "EUR/kWh"
        ),
    )
    return Scenario(
        name="reference-site",
        district=district,
        forecasts=forecasts,
        horizon_hours=site["horizon_hours"],
        overrides=overrides or {},
    )


# ------------------------------------------------------------------ result mapping


def from_copy_a(sol: Any) -> dict[str, Any]:
    d = sol.dispatch
    return {
        "reported_status": sol.status,
        "reported_algorithm": sol.algorithm,
        "reported_metadata": sol.metadata,
        "reported_total_cost_eur": sol.kpis.total_cost_eur,
        "grid_import_kwh": sol.kpis.grid_import_kwh,
        "grid_export_kwh": sol.kpis.grid_export_kwh,
        "battery_charge_kw": [x.battery_charge_kw for x in d],
        "battery_discharge_kw": [x.battery_discharge_kw for x in d],
        "soc_kwh": [x.battery_soc for x in d],
        "grid_import_kw": [x.grid_import_kw for x in d],
        "grid_export_kw": [x.grid_export_kw for x in d],
    }


def from_copy_b(sol: Any) -> dict[str, Any]:
    s = sol.sequences
    extra = sol.metadata.extra_info

    def col(name: str) -> list[float]:
        return [float(v) for v in s[name].values]

    return {
        "reported_status": str(sol.status),
        "reported_algorithm": sol.metadata.name,
        "reported_metadata": {k: v for k, v in extra.items() if k != "solve_time_s"},
        "reported_total_cost_eur": sol.scalars["total_cost_eur"],
        "grid_import_kwh": sol.scalars["grid_import_kwh"],
        "grid_export_kwh": sol.scalars["grid_export_kwh"],
        "battery_charge_kw": col("battery_charge_kw"),
        "battery_discharge_kw": col("battery_discharge_kw"),
        "soc_kwh": col("soc_kwh"),
        "grid_import_kw": col("grid_import_kw"),
        "grid_export_kw": col("grid_export_kw"),
    }


# ------------------------------------------------------------------ script checks


def check_schedule(site: dict[str, Any], r: dict[str, Any]) -> dict[str, Any]:
    """Violations measured by this script on the returned schedule (not by the copy)."""
    b = site["battery"]
    cap = b["capacity_kwh"]
    pv, load = np.array(site["pv_kw"]), np.array(site["load_kw"])
    c, dch = np.array(r["battery_charge_kw"]), np.array(r["battery_discharge_kw"])
    soc = np.array(r["soc_kwh"])
    gi, ge = np.array(r["grid_import_kw"]), np.array(r["grid_export_kw"])
    prev = np.concatenate(([b["soc_initial"] * cap], soc[:-1]))
    soc_step = soc - prev - b["charge_efficiency"] * c + dch / b["discharge_efficiency"]
    return {
        "max_energy_balance_residual_kw": float(
            np.abs(pv + gi + dch - load - ge - c).max()
        ),
        "max_soc_step_residual_kwh": float(np.abs(soc_step).max()),
        "soc_below_min_kwh": float(max(0.0, b["soc_min"] * cap - soc.min())),
        "soc_above_max_kwh": float(max(0.0, soc.max() - b["soc_max"] * cap)),
        "max_battery_power_over_limit_kw": float(
            max(0.0, c.max() - b["max_charge_kw"], dch.max() - b["max_discharge_kw"])
        ),
        "hours_charge_and_discharge": int(((c > TOL) & (dch > TOL)).sum()),
        "max_grid_over_limit_kw": float(
            max(0.0, gi.max() - site["grid_limit_kw"], ge.max() - site["grid_limit_kw"])
        ),
        "final_soc_minus_initial_kwh": float(soc[-1] - b["soc_initial"] * cap),
    }


# ----------------------------------------------------------------------- run loop


def run_copy(
    label: str,
    solve: Any,
    to_result: Any,
    site: dict[str, Any],
    runs: int = RUNS,
) -> dict[str, Any]:
    """Run `solve` `runs` times; keep the last result and the median wall time."""
    times: list[float] = []
    sol = None
    try:
        for _ in range(runs):
            t0 = time.perf_counter()
            sol = solve()
            times.append(time.perf_counter() - t0)
        res = to_result(sol)
        res.update(
            run="ok",
            runs=runs,
            wall_times_s=times,
            median_wall_time_s=statistics.median(times),
            script_checks=check_schedule(site, res),
        )
        return res
    except Exception as exc:  # noqa: BLE001 - record the real error text, never estimate
        return {
            "run": "failed",
            "runs_attempted": len(times) + 1,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def schedule_agreement(a: dict[str, Any], b: dict[str, Any]) -> dict[str, float] | None:
    if a.get("run") != "ok" or b.get("run") != "ok":
        return None

    def net(r: dict[str, Any]) -> np.ndarray:
        return np.array(r["battery_discharge_kw"]) - np.array(r["battery_charge_kw"])

    def grid(r: dict[str, Any]) -> np.ndarray:
        return np.array(r["grid_import_kw"]) - np.array(r["grid_export_kw"])

    return {
        "max_abs_diff_battery_net_kw": float(np.abs(net(a) - net(b)).max()),
        "max_abs_diff_soc_kwh": float(
            np.abs(np.array(a["soc_kwh"]) - np.array(b["soc_kwh"])).max()
        ),
        "max_abs_diff_grid_net_kw": float(np.abs(grid(a) - grid(b)).max()),
    }


# ------------------------------------------------------------------- static facts


def count_tests(paths: list[str]) -> dict[str, int]:
    return {
        p: len(
            re.findall(
                r"^\s*(?:async )?def test_", (REPO / p).read_text(), re.MULTILINE
            )
        )
        for p in paths
    }


def file_comparison(name: str) -> dict[str, Any]:
    a = (COPY_A / f"{name}.py").read_text().splitlines()
    b = (COPY_B / f"{name}.py").read_text().splitlines()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return {
        "lines_copy_a": len(a),
        "lines_copy_b": len(b),
        "identical_lines_in_common_blocks": sum(
            m.size for m in sm.get_matching_blocks()
        ),
        "line_similarity_ratio": round(sm.ratio(), 4),
    }


def code_facts() -> dict[str, Any]:
    weight_files = sorted(
        str(p.relative_to(REPO))
        for ext in ("pt", "pth", "ckpt", "safetensors")
        for p in REPO.rglob(f"*.{ext}")
        if "node_modules" not in p.parts and ".venv" not in p.parts
    )
    pat = re.compile(r"torch\.load|load_state_dict|\.pt\b|\.pth\b|from_pretrained")
    qmix = {
        "copy_a": COPY_A / "qmix.py",
        "copy_b": COPY_B / "qmix.py",
    }
    return {
        "weight_files_in_repo": weight_files,
        "qmix_weight_loading_lines": {
            k: [
                f"{i}: {line.strip()}"
                for i, line in enumerate(p.read_text().splitlines(), 1)
                if pat.search(line)
            ]
            for k, p in qmix.items()
        },
        "qmix_copy_b_trains_inside_solve": "self._train(" in qmix["copy_b"].read_text(),
        "qmix_copy_a_calls_train": "optimizer" in qmix["copy_a"].read_text(),
    }


# ------------------------------------------------------------------------- main


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    site = build_site()
    (OUT_DIR / "reference-site-inputs.json").write_text(
        json.dumps(site, indent=2) + "\n"
    )

    from app.services.optimization.algorithms.milp import solve_milp
    from app.services.optimization.algorithms.mpc import solve_mpc
    from app.services.optimization.algorithms.qmix import solve_qmix
    from app.services.optimization.algorithms.rule_based import solve_rule_based

    inputs_a = to_copy_a_inputs(site)
    scenario_b = to_copy_b_scenario(site)

    from ezcross_engine.algorithms.milp import MILPDispatch
    from ezcross_engine.algorithms.mpc import MPCDispatch
    from ezcross_engine.algorithms.rule_based import RuleBasedDispatch

    runs: dict[str, dict[str, Any]] = {a: {} for a in ALGORITHMS}
    runs["rule_based"]["copy_a"] = run_copy(
        "rule_based/a", lambda: solve_rule_based(inputs_a), from_copy_a, site
    )
    runs["rule_based"]["copy_b"] = run_copy(
        "rule_based/b", lambda: RuleBasedDispatch().solve(scenario_b), from_copy_b, site
    )
    runs["milp"]["copy_a"] = run_copy(
        "milp/a", lambda: solve_milp(inputs_a), from_copy_a, site
    )
    runs["milp"]["copy_b"] = run_copy(
        "milp/b", lambda: MILPDispatch().solve(scenario_b), from_copy_b, site
    )
    # Extra case: copy B's MILP forces the final SoC back to the initial SoC and caps
    # throughput at 1 cycle/day; copy A has neither. Matching those two inputs through
    # copy B's own override keys shows how much of the gap they explain. The objective
    # (copy B minimises export, copy A minimises cost) stays different.
    matched = to_copy_b_scenario(
        site,
        {
            "soc_last": site["battery"]["soc_min"],
            "bat_cycle": MATCHED_CYCLE_LIMIT,
        },
    )
    runs["milp"]["copy_b_matched_limits"] = run_copy(
        "milp/b-matched", lambda: MILPDispatch().solve(matched), from_copy_b, site
    )
    runs["mpc"]["copy_a"] = run_copy(
        "mpc/a", lambda: solve_mpc(inputs_a), from_copy_a, site
    )
    # One attempt only: the stub raises before doing any work.
    runs["mpc"]["copy_b"] = run_copy(
        "mpc/b",
        lambda: MPCDispatch().solve(scenario_b, None),
        from_copy_b,
        site,
        runs=1,
    )
    runs["qmix"]["copy_a"] = run_copy(
        "qmix/a", lambda: solve_qmix(inputs_a), from_copy_a, site
    )
    # Copy B trains a fresh policy inside every solve() and ships no weights, so
    # there is no inference-only path. Training one to fill the gap is out of scope.
    runs["qmix"]["copy_b"] = {
        "run": "skipped",
        "reason": (
            "QMIX.solve() in copy B trains a new policy from random initial weights on "
            "every call (_train, 40 episodes by default) and no trained weights exist "
            "in the repo; running it would mean training a model, which this "
            "comparison does not do."
        ),
    }

    for algo in ALGORITHMS:
        runs[algo]["schedule_agreement"] = schedule_agreement(
            runs[algo]["copy_a"], runs[algo]["copy_b"]
        )
    runs["milp"]["schedule_agreement_matched_limits"] = schedule_agreement(
        runs["milp"]["copy_a"], runs["milp"]["copy_b_matched_limits"]
    )

    static = {
        algo: {
            "file_comparison": file_comparison(algo),
            "tests_copy_a": count_tests(TESTS_A[algo]),
            "tests_copy_b": count_tests(TESTS_B[algo]),
        }
        for algo in ALGORITHMS
    }
    results = {
        "script": "scripts/compare_algorithm_copies.py",
        "seed": SEED,
        "runs_per_case": RUNS,
        "python": sys.version.split()[0],
        "package_versions": _versions(),
        "runs": runs,
        "static": static,
        "code_facts": code_facts(),
    }
    out = OUT_DIR / "results.json"
    out.write_text(json.dumps(results, indent=2, default=str) + "\n")
    print(f"wrote {out.relative_to(REPO)}")
    for algo in ALGORITHMS:
        for copy in ("copy_a", "copy_b", "copy_b_matched_limits"):
            if copy not in runs[algo]:
                continue
            r = runs[algo][copy]
            detail = (
                f"cost={r['reported_total_cost_eur']:.4f} "
                f"median={r['median_wall_time_s'] * 1000:.1f} ms"
                if r["run"] == "ok"
                else r.get("error", r.get("reason", ""))[:90]
            )
            print(f"{algo:11s} {copy}: {r['run']:8s} {detail}")


def _versions() -> dict[str, str]:
    import importlib.metadata as md

    return {
        p: md.version(p)
        for p in ("numpy", "scipy", "torch", "gymnasium", "pydantic", "xarray")
    }


if __name__ == "__main__":
    main()
