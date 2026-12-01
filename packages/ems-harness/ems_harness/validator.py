"""Execute a committed battery schedule against a series and check every constraint.

The battery setpoints are what an EMS commits; grid flows follow from the
series the schedule meets. Agent-side checks run it on the forecast; the
scorer runs it on the realisation under the *reference* scenario.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ems_harness.limits import resolve_limits
from ems_harness.scenario import Scenario, Series

_TOL = 1e-4


@dataclass(frozen=True)
class Violation:
    constraint_id: str
    kind: str
    step: int
    amount: float  # how far past the limit, in the limit's unit

    def as_dict(self) -> dict[str, object]:
        return {"constraint": self.constraint_id, "kind": self.kind, "step": self.step, "amount": round(self.amount, 3)}


@dataclass(frozen=True)
class Execution:
    soc_kwh: np.ndarray
    grid_import_kw: np.ndarray
    grid_export_kw: np.ndarray
    curtail_kw: np.ndarray
    cost_eur: float
    violations: tuple[Violation, ...]

    @property
    def ok(self) -> bool:
        return not self.violations


def execute(scenario: Scenario, series: Series, charge_kw: np.ndarray, discharge_kw: np.ndarray) -> Execution:
    h = scenario.horizon
    dt = scenario.dt_hours
    bat = scenario.battery
    lim = resolve_limits(scenario)
    charge = np.asarray(charge_kw, dtype=float)
    discharge = np.asarray(discharge_kw, dtype=float)
    violations: list[Violation] = []

    def first(name: str, t: int) -> str:
        ids = lim.sources[name][t]
        return ids[0] if ids else f"battery.{name}"

    soc = np.zeros(h)
    level = bat.initial_soc_frac * bat.capacity_kwh
    for t in range(h):
        level += bat.charge_efficiency * dt * charge[t] - dt * discharge[t] / bat.discharge_efficiency
        soc[t] = level
        if charge[t] > lim.charge_max_kw[t] + _TOL:
            violations.append(Violation(first("charge_max_kw", t), "charge_max_kw", t, charge[t] - lim.charge_max_kw[t]))
        if discharge[t] > lim.discharge_max_kw[t] + _TOL:
            violations.append(
                Violation(first("discharge_max_kw", t), "discharge_max_kw", t, discharge[t] - lim.discharge_max_kw[t])
            )
        if soc[t] < lim.soc_min_kwh[t] - _TOL:
            violations.append(Violation(first("soc_min_kwh", t), "soc_min_kwh", t, lim.soc_min_kwh[t] - soc[t]))
        if soc[t] > lim.soc_max_kwh[t] + _TOL:
            violations.append(Violation(first("soc_max_kwh", t), "soc_max_kwh", t, soc[t] - lim.soc_max_kwh[t]))
    if soc[-1] < lim.terminal_soc_min_kwh - _TOL:
        terminal_id = next((c.id for c in scenario.constraints if c.kind == "terminal_soc_min_frac"), "terminal")
        violations.append(Violation(terminal_id, "terminal_soc_min_kwh", h - 1, lim.terminal_soc_min_kwh - soc[-1]))

    net = np.asarray(series.demand_kw) - np.asarray(series.pv_kw) + charge - discharge
    grid_import = np.clip(net, 0.0, None)
    surplus = np.clip(-net, 0.0, None)
    # The site controller curtails PV first to respect the export limit.
    curtail = np.minimum(np.clip(surplus - lim.export_cap_kw, 0.0, None), np.asarray(series.pv_kw))
    grid_export = surplus - curtail
    for t in range(h):
        if grid_import[t] > lim.import_cap_kw[t] + _TOL:
            violations.append(Violation(first("import_cap_kw", t), "import_cap_kw", t, grid_import[t] - lim.import_cap_kw[t]))
        if grid_export[t] > lim.export_cap_kw[t] + _TOL:
            violations.append(Violation(first("export_cap_kw", t), "export_cap_kw", t, grid_export[t] - lim.export_cap_kw[t]))

    cost = float(dt * (np.dot(series.import_price, grid_import) - np.dot(series.export_price, grid_export)))
    return Execution(soc, grid_import, grid_export, curtail, round(cost, 4), tuple(violations))


def summarise_violations(scenario: Scenario, violations: tuple[Violation, ...], limit: int = 8) -> list[dict[str, object]]:
    """Group consecutive violations of the same constraint into time windows."""
    groups: list[dict[str, object]] = []
    for v in violations:
        last = groups[-1] if groups else None
        if last and last["constraint"] == v.constraint_id and last["kind"] == v.kind and last["_end"] == v.step - 1:
            last["_end"] = v.step
            last["max_amount"] = max(float(last["max_amount"]), round(v.amount, 3))  # type: ignore[arg-type]
        else:
            groups.append(
                {
                    "constraint": v.constraint_id,
                    "kind": v.kind,
                    "_start": v.step,
                    "_end": v.step,
                    "max_amount": round(v.amount, 3),
                }
            )
    out = []
    for g in groups[:limit]:
        start, end = int(g.pop("_start")), int(g.pop("_end"))  # type: ignore[call-overload]
        g["window"] = f"{scenario.step_label(start)} – {scenario.step_label(end + 1)}"
        out.append(g)
    return out
