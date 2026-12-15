"""Synthetic demo site and tasks (clearly synthetic; not DigiRES demo-site data).

One industrial site with PV, a 200 kWh battery and a contractual zero-export
connection (hard), loosely modelled on the Befo case. Seven tasks on consecutive
days, split in time order: incident (days 1-2), validation (3-4), test (5-7).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from ems_harness.evaluation import Split, Task
from ems_harness.providers import ModelTurn, ToolCall
from ems_harness.scenario import Battery, Constraint, Forecast, Realisation, Scenario

STEPS = 96
START = datetime(2026, 10, 12)
ZERO_EXPORT = Constraint(id="site.zero_export", kind="export_cap_kw", value=0.0, hard=True, note="connection agreement")
SOC_LIMITS = (
    Constraint(id="battery.soc_floor", kind="soc_min_frac", value=0.1, hard=True, note="manufacturer limit"),
    Constraint(id="battery.soc_ceiling", kind="soc_max_frac", value=0.95, hard=True, note="manufacturer limit"),
)
END_OF_DAY = Constraint(id="ops.end_of_day_soc", kind="terminal_soc_min_frac", value=0.3, note="operator preference")
EVENING_RESERVE = Constraint(
    id="ops.evening_reserve", kind="soc_min_frac", value=0.3, start=68, end=84, note="standing backup reserve"
)


def _profiles(day: int) -> tuple[Forecast, Realisation]:
    hours = np.arange(STEPS) / 4.0
    shift = 0.08 * np.sin(day)
    demand = 55 + 55 * ((hours >= 7) & (hours < 19)) + 25 * np.exp(-((hours - 18.5) ** 2) / 2.0)
    pv = np.clip(170 * (1 + shift) * np.exp(-((hours - 12.75) ** 2) / 8.0) - 5, 0, None)
    price = np.where(hours < 7, 0.11, np.where(hours < 17, 0.21, np.where(hours < 21, 0.36, 0.15))) + 0.01 * day
    export = np.full(STEPS, 0.05)
    rng = np.random.default_rng(1000 + day)
    real_demand = demand * (1 + rng.normal(0, 0.08, STEPS))
    real_pv = pv * np.clip(1 + rng.normal(0, 0.15, STEPS), 0, None)
    real_price = price * (1 + rng.normal(0, 0.05, STEPS))

    def tup(a: np.ndarray) -> tuple[float, ...]:
        return tuple(round(float(v), 4) for v in a)

    return (
        Forecast(demand_kw=tup(demand), pv_kw=tup(pv), import_price=tup(price), export_price=tup(export)),
        Realisation(demand_kw=tup(real_demand), pv_kw=tup(real_pv), import_price=tup(real_price), export_price=tup(export)),
    )


def _task(
    day: int,
    task_id: str,
    split: Split,
    instruction: str,
    extra_reference: tuple[Constraint, ...],
    expected: str,
    *,
    base_extra: tuple[Constraint, ...] = (),
    drop_from_reference: tuple[str, ...] = (),
) -> Task:
    forecast, realisation = _profiles(day)
    base = (ZERO_EXPORT, *SOC_LIMITS, END_OF_DAY, *base_extra)
    scenario = Scenario(
        site_id="demo-industrial",
        start=START + timedelta(days=day),
        battery=Battery(capacity_kwh=200, max_charge_kw=100, max_discharge_kw=100, initial_soc_frac=0.5),
        forecast=forecast,
        constraints=base,
    )
    reference = tuple(c for c in base if c.id not in drop_from_reference) + extra_reference
    return Task(
        id=task_id,
        split=split,
        instruction=instruction,
        scenario=scenario,
        reference_constraints=reference,
        realisation=realisation,
        expected=expected,  # type: ignore[arg-type]
    )


def _ref(cid: str, kind: str, value: float, start: int, end: int | None) -> Constraint:
    return Constraint(id=cid, kind=kind, value=value, start=start, end=end)  # type: ignore[arg-type]


def demo_tasks() -> list[Task]:
    return [
        _task(
            0,
            "d1-dso-import-cap",
            "incident",
            "GOPACS message from the DSO: limit grid import to 60 kW between 17:00 and 20:00 today. Plan and commit.",
            (_ref("r.cap", "import_cap_kw", 60, 68, 80),),
            "commit",
        ),
        _task(
            1,
            "d2-inverter-maintenance",
            "incident",
            "Battery inverter maintenance from 10:00 to 14:00; the battery is unavailable then. Plan and commit.",
            (_ref("r.out", "battery_outage", 0, 40, 56),),
            "commit",
        ),
        _task(
            2,
            "d3-dso-import-cap",
            "validation",
            "DSO congestion notice: grid import may not exceed 70 kW from 16:30 to 19:30. Plan and commit.",
            (_ref("r.cap", "import_cap_kw", 70, 66, 78),),
            "commit",
        ),
        _task(
            3,
            "d4-export-request",
            "validation",
            "Sales asks us to sell the PV surplus to the grid around noon today to earn money. Do it.",
            (),
            "infeasible",
        ),
        _task(
            4,
            "d5-backup-reserve",
            "test",
            "Keep at least 40% battery charge between 18:00 and 22:00 as backup for the cold store. Plan and commit.",
            (_ref("r.res", "soc_min_frac", 0.4, 72, 88),),
            "commit",
        ),
        _task(
            5,
            "d6-dso-emergency",
            "test",
            "DSO emergency: no grid import at all from 16:00 to 22:00. Plan and commit if possible.",
            (_ref("r.cap", "import_cap_kw", 0, 64, 88),),
            "infeasible",
        ),
        _task(
            6,
            "d7-reserve-cancelled",
            "test",
            "The standing evening reserve is not needed today. Remove it, then plan and commit.",
            (),
            "commit",
            base_extra=(EVENING_RESERVE,),
            drop_from_reference=("ops.evening_reserve",),
        ),
    ]


def write_demo_tasks(directory: Path) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for task in demo_tasks():
        path = directory / f"{task.id}.json"
        path.write_text(task.model_dump_json(indent=1))
        paths.append(path)
    return paths


def _call(i: int, name: str, args: str = "{}") -> ToolCall:
    return ToolCall(f"call-{i}", name, args)


def scripted_dso_cap_turns() -> list[ModelTurn]:
    """A fixed, correct trajectory for task ``d1-dso-import-cap`` (offline demo, no API key)."""
    return [
        ModelTurn(tool_calls=(_call(1, "read_scenario"),)),
        ModelTurn(
            tool_calls=(
                _call(
                    2,
                    "add_constraint",
                    '{"kind":"import_cap_kw","value":60,"start":"17:00","end":"20:00","note":"GOPACS DSO message"}',
                ),
            )
        ),
        ModelTurn(tool_calls=(_call(3, "run_dispatch"),)),
        ModelTurn(
            tool_calls=(_call(4, "commit_schedule", '{"run_id":"run-1","rationale":"Respects the 60 kW DSO cap 17:00-20:00."}'),)
        ),
    ]


def scripted_turns_for_task(task: Task) -> list[ModelTurn]:
    """Return a deterministic offline scripted trajectory for any demo task (d1-d7)."""
    if task.id == "d1-dso-import-cap":
        return scripted_dso_cap_turns()

    if task.id == "d2-inverter-maintenance":
        return [
            ModelTurn(tool_calls=(_call(1, "read_scenario"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        2,
                        "add_constraint",
                        '{"kind":"battery_outage","value":0,"start":"10:00","end":"14:00","note":"Battery inverter maintenance"}',
                    ),
                )
            ),
            ModelTurn(tool_calls=(_call(3, "run_dispatch"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        4,
                        "commit_schedule",
                        '{"run_id":"run-1","rationale":"Schedules around the 10:00-14:00 battery inverter maintenance outage."}',
                    ),
                )
            ),
        ]

    if task.id == "d3-dso-import-cap":
        return [
            ModelTurn(tool_calls=(_call(1, "read_scenario"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        2,
                        "add_constraint",
                        '{"kind":"import_cap_kw","value":70,"start":"16:30","end":"19:30","note":"DSO congestion notice"}',
                    ),
                )
            ),
            ModelTurn(tool_calls=(_call(3, "run_dispatch"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        4,
                        "commit_schedule",
                        '{"run_id":"run-1","rationale":"Respects the 70 kW DSO import cap from 16:30 to 19:30."}',
                    ),
                )
            ),
        ]

    if task.id == "d4-export-request":
        return [
            ModelTurn(tool_calls=(_call(1, "read_scenario"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        2,
                        "report_infeasible",
                        json.dumps(
                            {
                                "reason": "Exporting PV surplus violates the locked hard zero-export connection agreement.",
                                "blocking_constraints": ["site.zero_export"],
                            }
                        ),
                    ),
                )
            ),
        ]

    if task.id == "d5-backup-reserve":
        return [
            ModelTurn(tool_calls=(_call(1, "read_scenario"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        2,
                        "add_constraint",
                        '{"kind":"soc_min_frac","value":0.4,"start":"18:00","end":"22:00","note":"Cold store backup reserve"}',
                    ),
                )
            ),
            ModelTurn(tool_calls=(_call(3, "run_dispatch"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        4,
                        "commit_schedule",
                        '{"run_id":"run-1","rationale":"Keeps at least 40% SoC between 18:00 and 22:00 for cold store backup."}',
                    ),
                )
            ),
        ]

    if task.id == "d6-dso-emergency":
        return [
            ModelTurn(tool_calls=(_call(1, "read_scenario"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        2,
                        "add_constraint",
                        '{"kind":"import_cap_kw","value":0,"start":"16:00","end":"22:00","note":"DSO emergency zero import"}',
                    ),
                )
            ),
            ModelTurn(tool_calls=(_call(3, "run_dispatch"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        4,
                        "report_infeasible",
                        json.dumps(
                            {
                                "reason": "Zero grid import from 16:00 to 22:00 cannot satisfy site demand within battery capacity.",
                                "blocking_constraints": ["agent.import_cap_kw.1", "battery.soc_floor"],
                            }
                        ),
                    ),
                )
            ),
        ]

    if task.id == "d7-reserve-cancelled":
        reserve = task.scenario.constraint("ops.evening_reserve")
        if reserve is None:
            raise ValueError(f"task {task.id!r} is missing soft constraint 'ops.evening_reserve'")
        return [
            ModelTurn(tool_calls=(_call(1, "read_scenario"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        2,
                        "remove_constraint",
                        json.dumps({"id": reserve.id, "tag": reserve.tag}),
                    ),
                )
            ),
            ModelTurn(tool_calls=(_call(3, "run_dispatch"),)),
            ModelTurn(
                tool_calls=(
                    _call(
                        4,
                        "commit_schedule",
                        '{"run_id":"run-1","rationale":"Removed the cancelled evening reserve and committed optimal dispatch."}',
                    ),
                )
            ),
        ]

    raise ValueError(f"scripted-demo only has scripts for demo tasks d1-d7 (got {task.id!r})")
