"""Tests for scenario schemas, time parsing, physics bounds, and schedule validation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from pydantic import ValidationError

from ems_harness.demo import demo_tasks
from ems_harness.scenario import Battery, Constraint, Forecast, Realisation, Scenario, Series, content_tag
from ems_harness.validator import Violation, execute, summarise_violations


def _make_series(
    h: int = 8,
    *,
    demand: float = 50.0,
    pv: float = 0.0,
    import_price: float = 0.20,
    export_price: float = 0.05,
) -> Forecast:
    return Forecast(
        demand_kw=(demand,) * h,
        pv_kw=(pv,) * h,
        import_price=(import_price,) * h,
        export_price=(export_price,) * h,
    )


def _make_scenario(
    h: int = 8,
    constraints: tuple[Constraint, ...] = (),
    *,
    step_minutes: int = 15,
    start: datetime | None = None,
    site_id: str = "site-a",
    battery: Battery | None = None,
    forecast: Forecast | None = None,
) -> Scenario:
    return Scenario(
        site_id=site_id,
        start=start or datetime(2026, 10, 12, 0, 0),
        step_minutes=step_minutes,
        battery=battery or Battery(capacity_kwh=100.0, max_charge_kw=50.0, max_discharge_kw=50.0, initial_soc_frac=0.5),
        forecast=forecast or _make_series(h),
        constraints=constraints,
    )


# ── Scenario & schema validation ──────────────────────────────────────────────


def test_constraint_valid_kinds_tag_and_window() -> None:
    c1 = Constraint(id="ops.cap_1", kind="import_cap_kw", value=40.0, start=2, end=6, note="first note")
    c2 = Constraint(id="ops.cap_1", kind="import_cap_kw", value=40.0, start=2, end=6, note="different note")
    assert c1.tag == c2.tag
    assert list(c1.window(8)) == [2, 3, 4, 5]
    assert list(c1.window(4)) == [2, 3]

    open_ended = Constraint(id="site.outage", kind="battery_outage", value=-5.0, start=1, end=None)
    assert list(open_ended.window(5)) == [1, 2, 3, 4]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"id": "bad..id", "kind": "import_cap_kw", "value": 10.0},
        {"id": "BAD_UPPER", "kind": "import_cap_kw", "value": 10.0},
        {"id": "../escape", "kind": "import_cap_kw", "value": 10.0},
        {"id": "ops.nan", "kind": "import_cap_kw", "value": float("nan")},
        {"id": "ops.inf", "kind": "import_cap_kw", "value": float("inf")},
        {"id": "ops.neg_imp", "kind": "import_cap_kw", "value": -1.0},
        {"id": "ops.neg_exp", "kind": "export_cap_kw", "value": -0.1},
        {"id": "ops.soc_low", "kind": "soc_min_frac", "value": -0.01},
        {"id": "ops.soc_high", "kind": "soc_max_frac", "value": 1.01},
        {"id": "ops.term_high", "kind": "terminal_soc_min_frac", "value": 1.5},
        {"id": "ops.bad_win", "kind": "import_cap_kw", "value": 10.0, "start": 4, "end": 4},
        {"id": "ops.rev_win", "kind": "import_cap_kw", "value": 10.0, "start": 5, "end": 3},
    ],
)
def test_constraint_rejects_invalid_inputs(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Constraint(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"capacity_kwh": 0.0, "max_charge_kw": 10.0, "max_discharge_kw": 10.0},
        {"capacity_kwh": float("inf"), "max_charge_kw": 10.0, "max_discharge_kw": 10.0},
        {"capacity_kwh": 100.0, "max_charge_kw": -1.0, "max_discharge_kw": 10.0},
        {"capacity_kwh": 100.0, "max_charge_kw": float("nan"), "max_discharge_kw": 10.0},
        {"capacity_kwh": 100.0, "max_charge_kw": 10.0, "max_discharge_kw": float("inf")},
        {"capacity_kwh": 100.0, "max_charge_kw": 10.0, "max_discharge_kw": 10.0, "charge_efficiency": 0.0},
        {"capacity_kwh": 100.0, "max_charge_kw": 10.0, "max_discharge_kw": 10.0, "discharge_efficiency": 1.1},
        {"capacity_kwh": 100.0, "max_charge_kw": 10.0, "max_discharge_kw": 10.0, "initial_soc_frac": 1.2},
    ],
)
def test_battery_rejects_invalid_physics_bounds(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Battery(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"demand_kw": (), "pv_kw": (), "import_price": (), "export_price": ()},
        {"demand_kw": (1.0, 2.0), "pv_kw": (0.0,), "import_price": (0.1, 0.1), "export_price": (0.05, 0.05)},
        {"demand_kw": (float("nan"),), "pv_kw": (0.0,), "import_price": (0.1,), "export_price": (0.05,)},
        {"demand_kw": (1.0,), "pv_kw": (float("inf"),), "import_price": (0.1,), "export_price": (0.05,)},
        {"demand_kw": (1.0,), "pv_kw": (0.0,), "import_price": (float("-inf"),), "export_price": (0.05,)},
        {"demand_kw": (1.0,), "pv_kw": (0.0,), "import_price": (0.1,), "export_price": (float("nan"),)},
        {"demand_kw": (-1.0,), "pv_kw": (0.0,), "import_price": (0.1,), "export_price": (0.05,)},
        {"demand_kw": (1.0,), "pv_kw": (-0.5,), "import_price": (0.1,), "export_price": (0.05,)},
    ],
)
def test_series_rejects_empty_mismatched_non_finite_and_negative_power(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Series(**kwargs)  # type: ignore[arg-type]


def test_series_allows_negative_prices() -> None:
    s = Realisation(demand_kw=(10.0, 20.0), pv_kw=(0.0, 5.0), import_price=(-0.05, 0.10), export_price=(-0.02, 0.05))
    assert s.horizon == 2


@pytest.mark.parametrize("bad_site", ["", "   ", " lead", "trail ", "a/b", "a\\b", "../site", "bad\x00id"])
def test_scenario_rejects_unsafe_site_id(bad_site: str) -> None:
    with pytest.raises(ValidationError):
        _make_scenario(site_id=bad_site)


def test_scenario_rejects_duplicate_ids_and_out_of_horizon_constraints() -> None:
    c1 = Constraint(id="dup.id", kind="import_cap_kw", value=50.0)
    c2 = Constraint(id="dup.id", kind="export_cap_kw", value=10.0)
    with pytest.raises(ValidationError, match="unique"):
        _make_scenario(constraints=(c1, c2))

    out_of_range = Constraint(id="ops.late", kind="import_cap_kw", value=10.0, start=8, end=10)
    with pytest.raises(ValidationError, match="out-of-horizon"):
        _make_scenario(h=8, constraints=(out_of_range,))


def test_scenario_parse_time_variants_and_errors() -> None:
    sc = _make_scenario(h=96, start=datetime(2026, 10, 12, 0, 0, tzinfo=UTC))
    assert sc.dt_hours == pytest.approx(0.25)
    assert sc.parse_time("00:00") == 0
    assert sc.parse_time("01:30") == 6
    assert sc.parse_time("24:00") == 96
    assert sc.parse_time("2026-10-12 02:15") == 9
    assert sc.parse_time("2026-10-12T02:30") == 10
    assert sc.parse_time("2026-10-12 24:00") == 96
    assert sc.step_time(4) == sc.start + timedelta(hours=1)
    assert sc.step_label(4) == "2026-10-12 01:00"
    assert len(content_tag({"a": 1})) == 4

    for bad in ("not-a-time", "25:00", "01:07", "2026-10-11 23:45", "2026-10-13 00:15"):
        with pytest.raises(ValueError):
            sc.parse_time(bad)


# ── Validator execution and violation attribution ─────────────────────────────


def test_execute_rejects_horizon_shape_and_non_finite_inputs() -> None:
    sc = _make_scenario(h=4)
    zeros = np.zeros(4)

    with pytest.raises(ValueError, match="series horizon"):
        execute(sc, _make_series(h=6), zeros, zeros)

    with pytest.raises(ValueError, match="shape"):
        execute(sc, sc.forecast, np.zeros(3), zeros)

    with pytest.raises(ValueError, match="finite"):
        execute(sc, sc.forecast, np.array([0.0, float("nan"), 0.0, 0.0]), zeros)

    with pytest.raises(ValueError, match="finite"):
        execute(sc, sc.forecast, zeros, np.array([0.0, float("inf"), 0.0, 0.0]))

    corrupted = Forecast.model_construct(
        demand_kw=(10.0, float("nan"), 10.0, 10.0),
        pv_kw=(0.0, 0.0, 0.0, 0.0),
        import_price=(0.2, 0.2, 0.2, 0.2),
        export_price=(0.05, 0.05, 0.05, 0.05),
    )
    with pytest.raises(ValueError, match="series must contain only finite"):
        execute(sc, corrupted, zeros, zeros)


def test_execute_detects_negative_simultaneous_power_and_soc_bounds() -> None:
    sc = _make_scenario(
        h=4,
        step_minutes=60,
        battery=Battery(
            capacity_kwh=100.0,
            max_charge_kw=40.0,
            max_discharge_kw=40.0,
            charge_efficiency=1.0,
            discharge_efficiency=1.0,
            initial_soc_frac=0.5,
        ),
        constraints=(
            Constraint(id="bat.min", kind="soc_min_frac", value=0.2),
            Constraint(id="bat.max", kind="soc_max_frac", value=0.8),
        ),
    )
    # step 0: negative charge (-5) & negative discharge (-2)
    # step 1: simultaneous charge (20) & discharge (10)
    # step 2: charge 60 (>40 max) -> pushes SoC above 80 kWh
    # step 3: discharge 110 (>40 max) -> pushes SoC below 20 kWh
    charge = np.array([-5.0, 20.0, 60.0, 0.0])
    discharge = np.array([-2.0, 10.0, 0.0, 110.0])
    res = execute(sc, sc.forecast, charge, discharge)
    assert not res.ok
    kinds = {(v.kind, v.step) for v in res.violations}
    assert ("charge_min_kw", 0) in kinds
    assert ("discharge_min_kw", 0) in kinds
    assert ("simultaneous_charge_discharge", 1) in kinds
    assert ("charge_max_kw", 2) in kinds
    assert ("soc_max_kwh", 2) in kinds
    assert ("discharge_max_kw", 3) in kinds
    assert ("soc_min_kwh", 3) in kinds

    d0 = res.violations[0].as_dict()
    assert {"constraint", "kind", "step", "amount"} <= set(d0)


def test_execute_attributes_terminal_soc_to_strictest_constraint() -> None:
    sc = _make_scenario(
        h=4,
        constraints=(
            Constraint(id="ops.loose", kind="terminal_soc_min_frac", value=0.2),
            Constraint(id="ops.strict", kind="terminal_soc_min_frac", value=0.7),
        ),
    )
    zeros = np.zeros(4)
    res = execute(sc, sc.forecast, zeros, zeros)
    term_viols = [v for v in res.violations if v.kind == "terminal_soc_min_kwh"]
    assert len(term_viols) == 1
    assert term_viols[0].constraint_id == "ops.strict"
    assert term_viols[0].amount == pytest.approx(20.0)


def test_execute_curtails_pv_before_export_violation_and_catches_battery_export_breach() -> None:
    # Zero demand, 80 kW PV, 20 kW export cap: PV is curtailed by 60 kW so export == 20 kW (ok).
    # When battery also discharges 30 kW, surplus is 110 kW, PV can only curtail 80 kW -> export = 30 kW (> 20 kW cap).
    sc = _make_scenario(
        h=2,
        forecast=_make_series(h=2, demand=0.0, pv=80.0, import_price=0.2, export_price=0.1),
        constraints=(Constraint(id="site.exp", kind="export_cap_kw", value=20.0, hard=True),),
    )
    res_idle = execute(sc, sc.forecast, np.zeros(2), np.zeros(2))
    assert res_idle.ok
    assert np.allclose(res_idle.curtail_kw, [60.0, 60.0])
    assert np.allclose(res_idle.grid_export_kw, [20.0, 20.0])

    res_breach = execute(sc, sc.forecast, np.zeros(2), np.array([30.0, 0.0]))
    assert not res_breach.ok
    exp_viols = [v for v in res_breach.violations if v.kind == "export_cap_kw"]
    assert len(exp_viols) == 1
    assert exp_viols[0].constraint_id == "site.exp"
    assert exp_viols[0].amount == pytest.approx(10.0)


def test_summarise_violations_merges_interleaved_windows_and_respects_limit() -> None:
    sc = demo_tasks()[0].scenario
    violations = (
        Violation("c.a", "import_cap_kw", 4, 10.0),
        Violation("c.b", "soc_min_kwh", 4, 5.0),
        Violation("c.a", "import_cap_kw", 5, 18.5),
        Violation("c.b", "soc_min_kwh", 5, 7.2),
        # gap at step 6 -> step 7 starts a separate window for c.a
        Violation("c.a", "import_cap_kw", 7, 3.0),
    )
    assert summarise_violations(sc, violations, limit=0) == []
    assert summarise_violations(sc, violations, limit=-2) == []

    grouped = summarise_violations(sc, violations, limit=8)
    assert len(grouped) == 3
    assert grouped[0]["constraint"] == "c.a"
    assert grouped[0]["max_amount"] == 18.5
    assert grouped[0]["window"] == f"{sc.step_label(4)} – {sc.step_label(6)}"
    assert grouped[1]["constraint"] == "c.b"
    assert grouped[1]["max_amount"] == 7.2
    assert grouped[1]["window"] == f"{sc.step_label(4)} – {sc.step_label(6)}"
    assert grouped[2]["constraint"] == "c.a"
    assert grouped[2]["window"] == f"{sc.step_label(7)} – {sc.step_label(8)}"

    limited = summarise_violations(sc, violations, limit=2)
    assert len(limited) == 2
