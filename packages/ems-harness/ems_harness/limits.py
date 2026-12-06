"""Resolve a scenario's constraints into per-step limits shared by solver and validator."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ems_harness.scenario import Scenario

UNBOUNDED_KW = 1e6


@dataclass(frozen=True)
class Limits:
    import_cap_kw: np.ndarray
    export_cap_kw: np.ndarray
    soc_min_kwh: np.ndarray
    soc_max_kwh: np.ndarray
    charge_max_kw: np.ndarray
    discharge_max_kw: np.ndarray
    terminal_soc_min_kwh: float
    # step -> ids of constraints that set the binding value at that step
    sources: dict[str, list[list[str]]]
    terminal_soc_min_sources: tuple[str, ...] = ()


def resolve_limits(scenario: Scenario) -> Limits:
    h = scenario.horizon
    cap = scenario.battery.capacity_kwh
    arrays = {
        "import_cap_kw": np.full(h, UNBOUNDED_KW),
        "export_cap_kw": np.full(h, UNBOUNDED_KW),
        "soc_min_kwh": np.zeros(h),
        "soc_max_kwh": np.full(h, cap),
        "charge_max_kw": np.full(h, scenario.battery.max_charge_kw),
        "discharge_max_kw": np.full(h, scenario.battery.max_discharge_kw),
    }
    sources: dict[str, list[list[str]]] = {name: [[] for _ in range(h)] for name in arrays}
    terminal = 0.0
    terminal_sources: list[str] = []

    def tighten(name: str, step: int, value: float, cid: str, upper: bool) -> None:
        current = arrays[name][step]
        if (value < current) if upper else (value > current):
            arrays[name][step] = value
            sources[name][step] = [cid]
        elif value == current:
            sources[name][step].append(cid)

    for c in scenario.constraints:
        if c.kind == "terminal_soc_min_frac":
            target = c.value * cap
            if target > terminal:
                terminal = target
                terminal_sources = [c.id]
            elif target == terminal and target > 0.0:
                terminal_sources.append(c.id)
            continue
        for t in c.window(h):
            if c.kind == "import_cap_kw":
                tighten("import_cap_kw", t, max(c.value, 0.0), c.id, upper=True)
            elif c.kind == "export_cap_kw":
                tighten("export_cap_kw", t, max(c.value, 0.0), c.id, upper=True)
            elif c.kind == "soc_min_frac":
                tighten("soc_min_kwh", t, c.value * cap, c.id, upper=False)
            elif c.kind == "soc_max_frac":
                tighten("soc_max_kwh", t, c.value * cap, c.id, upper=True)
            elif c.kind == "battery_outage":
                tighten("charge_max_kw", t, 0.0, c.id, upper=True)
                tighten("discharge_max_kw", t, 0.0, c.id, upper=True)

    return Limits(
        terminal_soc_min_kwh=terminal,
        sources=sources,
        terminal_soc_min_sources=tuple(terminal_sources),
        **arrays,
    )
