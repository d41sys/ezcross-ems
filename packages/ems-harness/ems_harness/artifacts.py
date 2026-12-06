"""Run artifacts: full time series stay here; the model only sees compact summaries.

A run summary is KPIs plus the windows where a limit binds. Raw values are
available on demand through ``read_artifact`` in bounded slices.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from ems_harness.limits import Limits, resolve_limits
from ems_harness.scenario import Scenario
from ems_harness.solver import Dispatch

MAX_SLICE = 96
_BIND_TOL = 1e-3
_SAFE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}\Z")


def validate_artifact_id(value: str, field_name: str = "run_id") -> str:
    if not value or "\x00" in value or ".." in value or not _SAFE_ID.match(value):
        raise ValueError(f"unsafe {field_name}: {value!r}")
    return value


@dataclass(frozen=True)
class RunArtifact:
    run_id: str
    branch: str
    scenario_tag: str
    scenario: Scenario
    dispatch: Dispatch


@dataclass
class ArtifactStore:
    runs: dict[str, RunArtifact] = field(default_factory=dict)

    def put(self, branch: str, scenario: Scenario, dispatch: Dispatch) -> RunArtifact:
        validate_artifact_id(branch, "branch")
        run = RunArtifact(f"run-{len(self.runs) + 1}", branch, scenario.tag, scenario, dispatch)
        self.runs[run.run_id] = run
        return run

    def get(self, run_id: str) -> RunArtifact | None:
        validate_artifact_id(run_id, "run_id")
        return self.runs.get(run_id)

    def latest(self, branch: str) -> RunArtifact | None:
        validate_artifact_id(branch, "branch")
        return next((r for r in reversed(self.runs.values()) if r.branch == branch), None)


def _windows(mask: np.ndarray) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start: int | None = None
    for t, flag in enumerate(mask):
        if flag and start is None:
            start = t
        elif not flag and start is not None:
            spans.append((start, t))
            start = None
    if start is not None:
        spans.append((start, len(mask)))
    return spans


def binding_windows(scenario: Scenario, series: dict[str, np.ndarray], limits: Limits | None = None) -> list[str]:
    lim = limits or resolve_limits(scenario)
    checks = [
        ("grid import at cap", series["grid_import_kw"] >= lim.import_cap_kw - _BIND_TOL, "import_cap_kw", lim.import_cap_kw),
        (
            "grid export at cap",
            (series["grid_export_kw"] >= lim.export_cap_kw - _BIND_TOL) & (series["grid_export_kw"] > 0)
            | (series["curtail_kw"] > _BIND_TOL),
            "export_cap_kw",
            lim.export_cap_kw,
        ),
        ("SoC at minimum", series["soc_kwh"] <= lim.soc_min_kwh + _BIND_TOL, "soc_min_kwh", lim.soc_min_kwh),
        ("SoC at maximum", series["soc_kwh"] >= lim.soc_max_kwh - _BIND_TOL, "soc_max_kwh", lim.soc_max_kwh),
    ]
    lines: list[str] = []
    for label, mask, name, values in checks:
        for start, end in _windows(np.asarray(mask)):
            ids = sorted({cid for t in range(start, end) for cid in lim.sources[name][t]}) or ["battery limits"]
            lines.append(
                f"{label} {scenario.step_label(start)}–{scenario.step_label(end)[-5:]} "
                f"(limit {values[start]:.0f}; set by {', '.join(ids)})"
            )
    return lines


def run_summary(run: RunArtifact) -> dict[str, object]:
    d = run.dispatch
    if d.status != "optimal":
        return {"run_id": run.run_id, "status": d.status, "message": d.message, "scenario_tag": run.scenario_tag}
    s = d.series
    dt = run.scenario.dt_hours
    cap = run.scenario.battery.capacity_kwh
    return {
        "run_id": run.run_id,
        "status": d.status,
        "branch": run.branch,
        "scenario_tag": run.scenario_tag,
        "forecast_cost_eur": d.objective_eur,
        "import_kwh": round(float(s["grid_import_kw"].sum() * dt), 1),
        "export_kwh": round(float(s["grid_export_kw"].sum() * dt), 1),
        "curtailed_kwh": round(float(s["curtail_kw"].sum() * dt), 1),
        "peak_import_kw": round(float(s["grid_import_kw"].max()), 1),
        "battery_cycles": round(float(s["discharge_kw"].sum() * dt / cap), 2),
        "final_soc_frac": round(float(s["soc_kwh"][-1] / cap), 3),
        "binding": binding_windows(run.scenario, s)[:10],
    }


def read_slice(run: RunArtifact, field_name: str, start: int, end: int) -> dict[str, object]:
    if field_name not in run.dispatch.series:
        raise KeyError(f"field must be one of {sorted(run.dispatch.series)}")
    if start < 0 or start >= run.scenario.horizon or end <= start:
        raise ValueError(f"invalid slice window [{start}, {end}) for horizon {run.scenario.horizon}")
    end = min(end, start + MAX_SLICE, run.scenario.horizon)
    values = run.dispatch.series[field_name][start:end]
    return {
        "run_id": run.run_id,
        "field": field_name,
        "from": run.scenario.step_label(start),
        "step_minutes": run.scenario.step_minutes,
        "values": [round(float(v), 2) for v in values],
    }
