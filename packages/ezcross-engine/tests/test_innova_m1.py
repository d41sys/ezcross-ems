"""Innova M1: checkpoint resolution, the 09:00 D-1 gate, and catalog availability."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from ezcross_engine.forecasting import innova_m1 as m1
from ezcross_engine.forecasting import innova_m1_data
from ezcross_engine.forecasting.catalog import (
    INNOVA_M1_MODEL_ID,
    auto_candidates,
    model_availability,
    model_catalog,
)
from ezcross_engine.forecasting.innova_m1_data import (
    InnovaM1Paths,
    default_ioe_digires_dir,
)


def _install(initial: Path, *names: str, orphan: str | None = None) -> None:
    initial.mkdir(parents=True, exist_ok=True)
    for name in names:
        (initial / name).write_bytes(b"weights")
        (initial / f"{name}.ckpt").write_bytes(b"companion")
    if orphan:
        (initial / orphan).write_bytes(b"weights without companion")


def test_resolve_checkpoint_returns_exactly_the_asked_combo(tmp_path: Path) -> None:
    _install(
        tmp_path,
        "model_A_hp2_L96_w_s43.pt",
        "model_A_hp2_L96_w_s44.pt",
        "model_A_hp2_L96_shift_w_s42.pt",
    )

    default = m1.resolve_checkpoint(tmp_path)
    assert (default.lookback_hours, default.output_hours, default.seed) == (96, 40, 43)
    assert default.weighted and default.cfg_name == "hp2_L96_w"

    short = m1.resolve_checkpoint(tmp_path, output_hours=25, seed=42)
    assert short.output_hours == 25 and short.shift == m1.SHIFT
    assert short.filename == "model_A_hp2_L96_shift_w_s42.pt"


def test_resolve_checkpoint_never_substitutes_another_one(tmp_path: Path) -> None:
    _install(tmp_path, "model_A_hp2_L96_w_s43.pt")
    with pytest.raises(FileNotFoundError, match="seed 44"):
        m1.resolve_checkpoint(tmp_path, seed=44)
    with pytest.raises(FileNotFoundError):
        m1.resolve_checkpoint(tmp_path, lookback_hours=48)
    with pytest.raises(FileNotFoundError):
        m1.resolve_checkpoint(tmp_path, weighted=False)


def test_checkpoint_without_its_companion_file_is_not_installed(
    tmp_path: Path,
) -> None:
    _install(tmp_path, orphan="model_A_hp2_L96_w_s43.pt")
    assert m1.list_checkpoints(tmp_path) == []


def test_unknown_checkpoint_names_are_ignored(tmp_path: Path) -> None:
    _install(
        tmp_path, "model_A_hp2_L77_w_s43.pt", "notes.pt", "model_A_hp2_L96_w_s43.pt"
    )
    assert [c.stem for c in m1.list_checkpoints(tmp_path)] == ["model_A_hp2_L96_w_s43"]


# --- the gate, on a synthetic frame --------------------------------------------------------------

DAY = pd.Timestamp("2025-01-15")  # CET: local = UTC + 1 h
ICON, ECMWF = 1.0, 7.0


def _frame() -> pd.DataFrame:
    ts = pd.date_range("2025-01-05", "2025-01-20", freq="h")
    frame = pd.DataFrame({"ts_utc": ts})
    frame["DateTime_local"] = ts + pd.Timedelta(hours=1)
    frame["realisatie_kWh"] = 100.0
    frame["nominatie_kWh"] = 100.0
    for column in m1.CAL:
        frame[column] = 0.0
    for var in m1.VARS:
        frame[f"obs_{var}"] = 0.0
        frame[f"d2_{var}"] = ICON
    frame["d2_issued_at"] = frame["ts_utc"] - pd.Timedelta(hours=48)
    return frame


def _gate(frame: pd.DataFrame) -> pd.Timestamp:
    return m1.gate_utc(frame, DAY)


def _run(frame: pd.DataFrame, issued_at: pd.Timestamp) -> dict:
    index = pd.date_range(
        _gate(frame), _gate(frame) + pd.Timedelta(hours=m1.H - 1), freq="h"
    )
    values = pd.DataFrame(ECMWF, index=index, columns=m1.VARS)
    return {DAY - pd.Timedelta(days=1): (issued_at, values)}


def test_gate_is_0900_local_on_the_day_before() -> None:
    frame = _frame()
    assert _gate(frame) == pd.Timestamp("2025-01-14 08:00")  # 09:00 CET


def test_forecast_issued_after_the_gate_never_reaches_the_covariates() -> None:
    frame = _frame()
    gate = _gate(frame)
    late = gate + pd.Timedelta(hours=1)
    # Hours 35.. of the window were published by ICON only after the gate.
    late_hours = frame["ts_utc"] >= gate + pd.Timedelta(hours=35)
    frame.loc[late_hours, "d2_issued_at"] = late

    inputs = m1.day_inputs(
        frame, DAY, _run(frame, issued_at=gate - pd.Timedelta(hours=6))
    )

    m1.assert_gate_safe(inputs)
    assert inputs.icon_hours_from_ec18 == int(
        (late_hours & (frame["ts_utc"] <= gate + pd.Timedelta(hours=m1.H - 1))).sum()
    )
    window = inputs.covariates["d2icon"].loc[gate:, "temperature_2m"]
    assert (window.iloc[:35] == ICON).all()  # issued in time: ICON
    assert (window.iloc[35:] == ECMWF).all()  # issued late: replaced by the ECMWF run


def test_an_ecmwf_run_issued_after_the_gate_is_not_used() -> None:
    frame = _frame()
    gate = _gate(frame)

    inputs = m1.day_inputs(
        frame, DAY, _run(frame, issued_at=gate + pd.Timedelta(hours=1))
    )

    assert not inputs.ec18_run
    assert (inputs.covariates["ec18"].loc[gate:, "temperature_2m"] == ICON).all()
    m1.assert_gate_safe(inputs)


def test_a_day_with_hours_nobody_had_published_by_the_gate_is_refused() -> None:
    frame = _frame()
    gate = _gate(frame)
    frame.loc[frame["ts_utc"] >= gate + pd.Timedelta(hours=35), "d2_issued_at"] = (
        gate + pd.Timedelta(hours=1)
    )
    with pytest.raises(ValueError, match="no forecast issued by the gate"):
        m1.day_inputs(frame, DAY, {})


def test_assert_gate_safe_rejects_late_inputs() -> None:
    frame = _frame()
    gate = _gate(frame)
    inputs = m1.day_inputs(
        frame, DAY, _run(frame, issued_at=gate - pd.Timedelta(hours=6))
    )
    inputs.issued_at["ec18"] = gate + pd.Timedelta(hours=1)
    with pytest.raises(m1.GateLeakError, match="after the gate"):
        m1.assert_gate_safe(inputs)
    inputs.issued_at["ec18"] = gate
    inputs.history_end = gate
    with pytest.raises(m1.GateLeakError, match="not before the gate"):
        m1.assert_gate_safe(inputs)


def test_member_forecast_mix_is_the_mean_of_the_two_weather_members() -> None:
    index = pd.date_range("2025-01-15", periods=3, freq="h")
    full = pd.DataFrame(
        {"d1_ec18": [10.0, 20.0, 30.0], "d1_d2icon": [20.0, 40.0, 50.0]}, index=index
    )
    assert m1.member_forecast(full, "mix").tolist() == [15.0, 30.0, 40.0]
    assert m1.member_forecast(full, "ec18").tolist() == [10.0, 20.0, 30.0]
    assert m1.member_forecast(full, "d2icon").tolist() == [20.0, 40.0, 50.0]


def test_member_forecast_refuses_an_unknown_weather_source() -> None:
    full = pd.DataFrame({"d1_ec18": [1.0], "d1_d2icon": [1.0]})
    with pytest.raises((ValueError, KeyError)):
        m1.member_forecast(full, "observed")


# --- catalog availability ----------------------------------------------------------------------


def _paths(ioe_dir: Path) -> InnovaM1Paths:
    return InnovaM1Paths.from_ioe_dir(ioe_dir)


def _install_data(ioe_dir: Path) -> None:
    base = _paths(ioe_dir).data
    for name in (
        *innova_m1_data.REQUIRED_FILES,
        f"{innova_m1_data.ICON_DIR}/x.parquet",
    ):
        target = base / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")


def _entry(ioe_dir: Path, forecast_type: str = "electric_demand"):
    catalog = model_catalog(
        forecast_type, model_dir=ioe_dir / "models", innova_m1_paths=_paths(ioe_dir)
    )
    return next(m for m in catalog["models"] if m["id"] == INNOVA_M1_MODEL_ID)


def test_m1_is_unavailable_until_checkpoints_and_data_are_installed(
    tmp_path: Path,
) -> None:
    entry = _entry(tmp_path)
    assert not entry["available"]
    assert "checkpoints" in entry["unavailable_reason"]
    assert str(_paths(tmp_path).checkpoints) in entry["unavailable_reason"]
    assert "IOE_DIGIRES_DIR" in entry["unavailable_reason"]

    _install(_paths(tmp_path).checkpoints, "model_A_hp2_L96_w_s43.pt")
    entry = _entry(tmp_path)
    assert not entry["available"]  # weights alone are not enough: no data yet
    assert "data" in entry["unavailable_reason"].lower()
    assert str(_paths(tmp_path).data) in entry["unavailable_reason"]


def test_m1_is_available_with_checkpoints_and_data_and_lists_what_can_run(
    tmp_path: Path,
) -> None:
    _install(
        _paths(tmp_path).checkpoints,
        "model_A_hp2_L96_w_s43.pt",
        "model_A_hp2_L48_shift_s42.pt",
    )
    _install_data(tmp_path)

    entry = _entry(tmp_path)

    assert entry["available"], entry["unavailable_reason"]
    assert {
        (c["lookback_hours"], c["output_hours"], c["seed"])
        for c in entry["checkpoints"]
    } == {
        (96, 40, 43),
        (48, 25, 42),
    }
    assert entry["gate_safe_weather"]["milestone"] == "M1"
    assert entry["gate_safe_weather"]["default_weather_source"] == "mix"


def test_m1_only_runs_for_electric_demand(tmp_path: Path) -> None:
    _install(_paths(tmp_path).checkpoints, "model_A_hp2_L96_w_s43.pt")
    _install_data(tmp_path)
    paths = _paths(tmp_path)
    assert model_availability(
        INNOVA_M1_MODEL_ID, "electric_demand", innova_m1_paths=paths
    ).available
    assert not model_availability(
        INNOVA_M1_MODEL_ID, "pv_generation", innova_m1_paths=paths
    ).available


def test_installed_m1_never_enters_the_auto_tournament(tmp_path: Path) -> None:
    _install(_paths(tmp_path).checkpoints, "model_A_hp2_L96_w_s43.pt")
    _install_data(tmp_path)
    assert INNOVA_M1_MODEL_ID not in auto_candidates(
        "electric_demand", innova_m1_paths=_paths(tmp_path)
    )


def test_paths_follow_the_ioe_digires_layout_and_the_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IOE_DIGIRES_DIR", str(tmp_path))
    paths = InnovaM1Paths.from_ioe_dir()
    assert paths.ioe_dir == tmp_path
    assert paths.checkpoints == tmp_path / "backend/model-artifacts/innova-m1/initial"
    assert paths.data == tmp_path / "tools/site-api-sim/data/innova_m1/data"
    assert paths.reference == tmp_path / "tools/site-api-sim/data/innova_m1/reference"

    monkeypatch.delenv("IOE_DIGIRES_DIR")
    assert default_ioe_digires_dir().name == "ioe-digires"
