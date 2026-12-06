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
    if series.horizon != h:
        raise ValueError(f"series horizon {series.horizon} != scenario horizon {h}")
    dt = scenario.dt_hours
    bat = scenario.battery
    lim = resolve_limits(scenario)
    charge = np.asarray(charge_kw, dtype=float)
    discharge = np.asarray(discharge_kw, dtype=float)
    if charge.shape != (h,) or discharge.shape != (h,):
        raise ValueError(f"charge_kw and discharge_kw must have shape ({h},)")
    if not (np.all(np.isfinite(charge)) and np.all(np.isfinite(discharge))):
        raise ValueError("charge_kw and discharge_kw must contain only finite values")
    demand = np.asarray(series.demand_kw, dtype=float)
    pv = np.asarray(series.pv_kw, dtype=float)
    import_price = np.asarray(series.import_price, dtype=float)
    export_price = np.asarray(series.export_price, dtype=float)
    if not (
        np.all(np.isfinite(demand))
        and np.all(np.isfinite(pv))
        and np.all(np.isfinite(import_price))
        and np.all(np.isfinite(export_price))
    ):
        raise ValueError("series must contain only finite values")
    violations: list[Violation] = []

    def first(name: str, t: int) -> str:
        ids = lim.sources[name][t]
        return ids[0] if ids else f"battery.{name}"

    soc = np.zeros(h)
    level = bat.initial_soc_frac * bat.capacity_kwh
    for t in range(h):
        level += bat.charge_efficiency * dt * charge[t] - dt * discharge[t] / bat.discharge_efficiency
        soc[t] = level
        if charge[t] < -_TOL:
            violations.append(Violation(first("charge_max_kw", t), "charge_min_kw", t, -charge[t]))
        if discharge[t] < -_TOL:
            violations.append(Violation(first("discharge_max_kw", t), "discharge_min_kw", t, -discharge[t]))
        if charge[t] > _TOL and discharge[t] > _TOL:
            violations.append(
                Violation("battery.mutual_exclusion", "simultaneous_charge_discharge", t, min(charge[t], discharge[t]))
            )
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
        terminal_id = (
            lim.terminal_soc_min_sources[0]
            if lim.terminal_soc_min_sources
            else next((c.id for c in scenario.constraints if c.kind == "terminal_soc_min_frac"), "terminal")
        )
        violations.append(Violation(terminal_id, "terminal_soc_min_kwh", h - 1, lim.terminal_soc_min_kwh - soc[-1]))

    net = demand - pv + charge - discharge
    grid_import = np.clip(net, 0.0, None)
    surplus = np.clip(-net, 0.0, None)
    # The site controller curtails PV first to respect the export limit.
    curtail = np.minimum(np.clip(surplus - lim.export_cap_kw, 0.0, None), np.clip(pv, 0.0, None))
    grid_export = surplus - curtail
    for t in range(h):
        if grid_import[t] > lim.import_cap_kw[t] + _TOL:
            violations.append(Violation(first("import_cap_kw", t), "import_cap_kw", t, grid_import[t] - lim.import_cap_kw[t]))
        if grid_export[t] > lim.export_cap_kw[t] + _TOL:
            violations.append(Violation(first("export_cap_kw", t), "export_cap_kw", t, grid_export[t] - lim.export_cap_kw[t]))

    cost = float(dt * (np.dot(import_price, grid_import) - np.dot(export_price, grid_export)))
    return Execution(soc, grid_import, grid_export, curtail, round(cost, 4), tuple(violations))


def summarise_violations(scenario: Scenario, violations: tuple[Violation, ...], limit: int = 8) -> list[dict[str, object]]:
    """Group consecutive violations of the same constraint into time windows."""
    if limit <= 0:
        return []
    groups: list[dict[str, object]] = []
    open_by_key: dict[tuple[str, str], dict[str, object]] = {}
    for v in violations:
        key = (v.constraint_id, v.kind)
        prev = open_by_key.get(key)
        if prev is not None and prev["_end"] == v.step - 1:
            prev["_end"] = v.step
            prev["max_amount"] = max(float(prev["max_amount"]), round(v.amount, 3))  # type: ignore[arg-type]
        else:
            group: dict[str, object] = {
                "constraint": v.constraint_id,
                "kind": v.kind,
                "_start": v.step,
                "_end": v.step,
                "max_amount": round(v.amount, 3),
            }
            groups.append(group)
            open_by_key[key] = group
    out = []
    for g in groups[:limit]:
        start, end = int(g.pop("_start")), int(g.pop("_end"))  # type: ignore[call-overload]
        g["window"] = f"{scenario.step_label(start)} – {scenario.step_label(end + 1)}"
        out.append(g)
    return out
