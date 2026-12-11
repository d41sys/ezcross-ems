"""Comprehensive hardening test suite for forecast & KPI calculation modules.

Covers Issue #255 across:
  - app.services.calculations.forecast_demand
  - app.services.calculations.forecast_pv
  - app.services.calculations.forecast_eda
  - app.services.calculations.kpi_suite
"""

from __future__ import annotations

import ast
import copy
import datetime
import json
import math
import pathlib
import random
from typing import Any

import numpy as np
import pytest

from app.services.calculations import (
    forecast_demand,
    forecast_eda,
    forecast_pv,
    kpi_suite,
)
from app.services.calculations.forecast_demand import (
    forecast_demand_24h,
    forecast_demand_degree_day,
)
from app.services.calculations.forecast_eda import (
    _format_duration,
    _format_resolution,
    _group_means,
    _hourly_acf,
    _round,
    _round_or_none,
    _safe_mean_and_std,
    _safe_pearson,
    _safe_percentiles,
    calculate_forecast_eda,
    detect_numeric_columns,
    detect_timestamp_column,
    parse_finite_float,
    parse_wallclock_timestamp,
    resolve_forecast_columns,
)
from app.services.calculations.forecast_pv import (
    forecast_pv as run_forecast_pv,
)
from app.services.calculations.forecast_pv import (
    forecast_pv_168h,
    quick_annual_yield_kwh,
)
from app.services.calculations.kpi_suite import (
    _emission_factor,
    _round2,
    _round4,
    _safe_div,
    compute_full_kpi_suite,
)

# ---------------------------------------------------------------------------
# Shared assertion helpers
# ---------------------------------------------------------------------------

_BAD_FLOATS: tuple[Any, ...] = (
    float("nan"),
    float("inf"),
    float("-inf"),
    True,
    False,
    "10.0",
    None,
    10**400,
)

_FORBIDDEN_IMPORTS: frozenset[str] = frozenset(
    {
        "sqlalchemy",
        "fastapi",
        "celery",
        "httpx",
        "requests",
        "aiohttp",
        "redis",
        "asyncpg",
        "psycopg",
        "psycopg2",
        "sqlite3",
        "os",
        "pathlib",
        "subprocess",
        "socket",
    }
)


def _assert_json_safe_and_no_neg_zero(payload: Any) -> None:
    """Assert payload serializes with allow_nan=False and contains no -0.0."""
    serialized = json.dumps(payload, allow_nan=False)
    assert serialized

    def _walk(obj: Any, path: str) -> None:
        if isinstance(obj, bool):
            return
        if isinstance(obj, float):
            assert math.isfinite(obj), f"Non-finite float at {path}: {obj!r}"
            assert not (obj == 0.0 and math.copysign(1.0, obj) < 0.0), (
                f"Negative zero at {path}"
            )
        elif isinstance(obj, dict):
            for key, value in obj.items():
                _walk(value, f"{path}.{key}")
        elif isinstance(obj, (list, tuple)):
            for idx, value in enumerate(obj):
                _walk(value, f"{path}[{idx}]")

    _walk(payload, "$")


def _sample_dispatch(
    n: int = 24,
    *,
    grid_import_kw: float = 4.0,
    grid_export_kw: float = 1.0,
    battery_charge_kw: float = 2.0,
    battery_discharge_kw: float = 1.0,
    battery_soc: float | None = 10.0,
) -> list[dict[str, Any]]:
    return [
        {
            "hour": h,
            "grid_import_kw": grid_import_kw,
            "grid_export_kw": grid_export_kw,
            "battery_charge_kw": battery_charge_kw,
            "battery_discharge_kw": battery_discharge_kw,
            "battery_soc": battery_soc,
        }
        for h in range(n)
    ]


def _kpi_kwargs(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "dispatch": _sample_dispatch(24),
        "pv_forecast_p50": [3.0] * 24,
        "demand_forecast": [6.0] * 24,
        "tariffs_import": [0.25] * 24,
        "tariffs_export": [0.10] * 24,
        "capex_eur": 10_000.0,
        "discount_rate": 0.05,
        "project_lifetime_years": 20,
        "country": "NL",
        "algorithm": "milp",
        "solve_time_s": 0.25,
        "forecast_mape_pct": 4.2,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Module purity verification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "module",
    [forecast_demand, forecast_pv, forecast_eda, kpi_suite],
)
def test_modules_have_pure_imports_only(module: Any) -> None:
    src_path = pathlib.Path(module.__file__)
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])
    assert imported_roots.isdisjoint(_FORBIDDEN_IMPORTS), (
        f"{src_path.name} imported forbidden modules: "
        f"{imported_roots & _FORBIDDEN_IMPORTS}"
    )


# ---------------------------------------------------------------------------
# 1. forecast_demand.py hardening tests
# ---------------------------------------------------------------------------


class TestForecastDemandHardening:
    def test_degree_day_reference_energy_conservation(self) -> None:
        temps = [5.0] * 4380 + [28.0] * 4380
        res = forecast_demand_degree_day("RESIDENTIAL", 100.0, "NL", temps)
        _assert_json_safe_and_no_neg_zero(res)
        # TABULA RESIDENTIAL NL: heat=80*100=8000, cool=10*100=1000, elec=30*100=3000
        assert res["annual_heating_kwh"] == pytest.approx(8000.0, abs=1.0)
        assert res["annual_cooling_kwh"] == pytest.approx(1000.0, abs=1.0)
        assert res["annual_electricity_kwh"] == pytest.approx(3000.0, abs=1.0)
        assert len(res["hourly_heating_kwh"]) == 8760
        assert len(res["hourly_cooling_kwh"]) == 8760
        assert len(res["hourly_electricity_kwh"]) == 8760

    def test_degree_day_country_factors_and_neutral_temps(self) -> None:
        # Neutral temps (between 15.5 and 22.0) yield zero heating and zero cooling
        res_neutral = forecast_demand_degree_day("OFFICE", 200.0, "XX", [18.0] * 24)
        _assert_json_safe_and_no_neg_zero(res_neutral)
        assert res_neutral["annual_heating_kwh"] == 0.0
        assert res_neutral["annual_cooling_kwh"] == 0.0
        assert res_neutral["annual_electricity_kwh"] == pytest.approx(16000.0, abs=1.0)

        res_se = forecast_demand_degree_day("UNKNOWN_TYPE", 100.0, "SE", [0.0] * 24)
        res_be = forecast_demand_degree_day("UNKNOWN_TYPE", 100.0, "BE", [0.0] * 24)
        assert res_se["annual_heating_kwh"] > res_be["annual_heating_kwh"]

    def test_degree_day_zero_floor_area_and_negative_zero(self) -> None:
        res = forecast_demand_degree_day("RESIDENTIAL", -0.0, "NL", [-0.0] * 24)
        _assert_json_safe_and_no_neg_zero(res)
        assert res["annual_heating_kwh"] == 0.0
        assert res["annual_cooling_kwh"] == 0.0
        assert res["annual_electricity_kwh"] == 0.0

    def test_degree_day_extreme_temperatures_no_overflow(self) -> None:
        temps = [-1e300, 1e300, -1e300, 1e300]
        res = forecast_demand_degree_day("OFFICE", 100.0, "NL", temps)
        _assert_json_safe_and_no_neg_zero(res)
        assert res["annual_heating_kwh"] == pytest.approx(5500.0, abs=0.5)
        assert res["annual_cooling_kwh"] == pytest.approx(3000.0, abs=0.5)

    def test_degree_day_caller_immutability(self) -> None:
        temps = [5.0, 10.0, 25.0, 30.0]
        snapshot = copy.deepcopy(temps)
        forecast_demand_degree_day("RETAIL", 150.0, "BE", temps)
        assert temps == snapshot

    @pytest.mark.parametrize("bad_area", [*_BAD_FLOATS, -1.0, -1e-9, 1e307])
    def test_degree_day_rejects_invalid_floor_area(self, bad_area: Any) -> None:
        with pytest.raises(ValueError):
            forecast_demand_degree_day("RESIDENTIAL", bad_area, "NL", [10.0] * 24)

    @pytest.mark.parametrize("bad_str", ["", "   ", None, 123, True])
    def test_degree_day_rejects_invalid_strings(self, bad_str: Any) -> None:
        with pytest.raises(ValueError):
            forecast_demand_degree_day(bad_str, 100.0, "NL", [10.0] * 24)
        with pytest.raises(ValueError):
            forecast_demand_degree_day("RESIDENTIAL", 100.0, bad_str, [10.0] * 24)

    @pytest.mark.parametrize(
        "bad_temps",
        [
            [],
            "10.0",
            b"123",
            None,
            [10.0, float("nan")],
            [10.0, float("inf")],
            [10.0, float("-inf")],
            [10.0, True],
            [10.0, False],
            [10.0, "10.0"],
            [10**400],
        ],
    )
    def test_degree_day_rejects_invalid_temps(self, bad_temps: Any) -> None:
        with pytest.raises(ValueError):
            forecast_demand_degree_day("RESIDENTIAL", 100.0, "NL", bad_temps)

    def test_demand_24h_short_and_long_series_and_immutability(self) -> None:
        short_temps = [5.0, 6.0, 7.0]
        short_copy = list(short_temps)
        res_short = forecast_demand_24h("OFFICE", 100.0, "NL", short_temps, 1)
        _assert_json_safe_and_no_neg_zero(res_short)
        assert short_temps == short_copy
        assert len(res_short["heating_kwh"]) == 24
        assert len(res_short["forecast_temps"]) == 24
        assert res_short["forecast_temps"][:3] == [5.0, 6.0, 7.0]
        assert res_short["forecast_temps"][3:] == [10.0] * 21

        # Mutating returned list does not affect caller
        long_temps = [8.0] * 30
        res_long = forecast_demand_24h("OFFICE", 100.0, "NL", long_temps, 5)
        res_long["forecast_temps"][0] = 999.0
        assert long_temps[0] == 8.0

        # Weekend commercial electricity is half of weekday
        weekday = forecast_demand_24h("OFFICE", 100.0, "NL", [18.0] * 24, day_of_week=2)
        weekend = forecast_demand_24h("OFFICE", 100.0, "NL", [18.0] * 24, day_of_week=6)
        assert math.fsum(weekend["electricity_kwh"]) == pytest.approx(
            0.5 * math.fsum(weekday["electricity_kwh"]), rel=1e-3
        )

    def test_demand_24h_validates_all_tail_elements(self) -> None:
        # Even invalid element beyond index 23 must be rejected
        temps = [10.0] * 24 + [float("nan")]
        with pytest.raises(ValueError):
            forecast_demand_24h("RESIDENTIAL", 100.0, "NL", temps)

    @pytest.mark.parametrize("bad_dow", [-1, 7, 100, True, False, 1.5, "1", None])
    def test_demand_24h_rejects_invalid_day_of_week(self, bad_dow: Any) -> None:
        with pytest.raises(ValueError):
            forecast_demand_24h("OFFICE", 100.0, "NL", [10.0] * 24, day_of_week=bad_dow)

    def test_demand_24h_rejects_empty_and_handles_extreme_area(self) -> None:
        with pytest.raises(ValueError):
            forecast_demand_24h("OFFICE", 100.0, "NL", [])
        # Extreme finite area remains finite in 24h daily scaling
        res = forecast_demand_24h("PRODUCTION", 1e308, "NL", [10.0] * 24)
        _assert_json_safe_and_no_neg_zero(res)

    def test_demand_randomized_fuzz_invariants(self) -> None:
        rng = random.Random(255)
        types = ["RESIDENTIAL", "OFFICE", "SCHOOL", "RETAIL", "HOTEL", "MIXED"]
        countries = ["NL", "SE", "BE", "DE"]
        for _ in range(30):
            bt = rng.choice(types)
            ctry = rng.choice(countries)
            area = rng.uniform(0.0, 5000.0)
            temps = [rng.uniform(-30.0, 45.0) for _ in range(24)]
            dow = rng.randint(0, 6)
            res24 = forecast_demand_24h(bt, area, ctry, temps, dow)
            _assert_json_safe_and_no_neg_zero(res24)
            assert all(v >= 0.0 for v in res24["total_kwh"])
            for h_v, c_v, e_v, t_v in zip(
                res24["heating_kwh"],
                res24["cooling_kwh"],
                res24["electricity_kwh"],
                res24["total_kwh"],
                strict=True,
            ):
                assert t_v == pytest.approx(h_v + c_v + e_v, abs=1e-3)

            res_dd = forecast_demand_degree_day(bt, area, ctry, temps)
            _assert_json_safe_and_no_neg_zero(res_dd)
            assert res_dd["annual_heating_kwh"] >= 0.0
            assert res_dd["annual_cooling_kwh"] >= 0.0
            assert res_dd["annual_electricity_kwh"] >= 0.0


# ---------------------------------------------------------------------------
# 2. forecast_pv.py hardening tests
# ---------------------------------------------------------------------------


class TestForecastPvHardening:
    def test_pv_reference_bands_and_config_override(self) -> None:
        cfg = {"forecast_pv": {"system_loss": 0.20, "uncertainty": 0.10}}
        cfg_copy = copy.deepcopy(cfg)
        temps = [15.0] * 8760
        temps_copy = list(temps)

        res = run_forecast_pv(
            capacity_kw=10.0,
            latitude=52.1,
            country="NL",
            tilt=30.0,
            azimuth=180.0,
            hourly_temps=temps,
            config=cfg,
        )
        _assert_json_safe_and_no_neg_zero(res)
        assert cfg == cfg_copy
        assert temps == temps_copy
        assert len(res["hourly_kwh_p50"]) == 8760
        assert res["annual_kwh"] == pytest.approx(
            round(math.fsum(res["hourly_kwh_p50"]), 1)
        )
        assert res["specific_yield_kwh_kwp"] == pytest.approx(
            round(res["annual_kwh"] / 10.0, 1)
        )
        for p10, p50, p90 in zip(
            res["hourly_kwh_p10"],
            res["hourly_kwh_p50"],
            res["hourly_kwh_p90"],
            strict=True,
        ):
            assert 0.0 <= p10 <= p50 <= p90

    def test_pv_zero_capacity_and_extreme_latitudes_and_heat(self) -> None:
        res_zero = run_forecast_pv(capacity_kw=-0.0, latitude=0.0, country="NL")
        _assert_json_safe_and_no_neg_zero(res_zero)
        assert res_zero["annual_kwh"] == 0.0
        assert res_zero["specific_yield_kwh_kwp"] == 0.0
        assert all(v == 0.0 for v in res_zero["hourly_kwh_p50"])

        # Extreme heat makes temp_factor negative -> clamped to 0.0
        res_hot = run_forecast_pv(
            capacity_kw=5.0,
            latitude=52.0,
            country="NL",
            hourly_temps=[500.0] * 8760,
        )
        _assert_json_safe_and_no_neg_zero(res_hot)
        assert res_hot["annual_kwh"] == 0.0

        # Polar latitude boundary (-90 and +90) and empty forecast_pv sub-config
        res_pole = run_forecast_pv(
            capacity_kw=5.0,
            latitude=90.0,
            country="SE",
            tilt=0.0,
            azimuth=360.0,
            config={},
        )
        _assert_json_safe_and_no_neg_zero(res_pole)
        assert res_pole["annual_kwh"] >= 0.0

    def test_pv_168h_monotonic_iso_timestamps_and_end_of_year_slice(self) -> None:
        # start_hour past Jan 28 (hour 700 = Jan 30) previously produced duplicate dates
        res = forecast_pv_168h(
            capacity_kw=10.0, latitude=52.1, country="NL", start_hour=700
        )
        _assert_json_safe_and_no_neg_zero(res)
        assert res["horizon_hours"] == 168
        parsed = [
            datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
            for ts in res["timestamps"]
        ]
        assert len(set(parsed)) == 168
        for prev, curr in zip(parsed, parsed[1:], strict=False):
            assert curr - prev == datetime.timedelta(hours=1)

        # Tail slice near year end
        tail = forecast_pv_168h(
            capacity_kw=10.0, latitude=52.1, country="NL", start_hour=8700
        )
        _assert_json_safe_and_no_neg_zero(tail)
        assert tail["horizon_hours"] == 60
        assert len(tail["timestamps"]) == 60

    def test_quick_annual_yield_reference_and_boundaries(self) -> None:
        # At lat=0: PSH = 1800, PR = 0.86 => 10 * 1800 * 0.86 = 15480
        assert quick_annual_yield_kwh(10.0, 0.0) == 15480.0
        # At lat=90: PSH clamped to 800 => 10 * 800 * 0.86 = 6880
        assert quick_annual_yield_kwh(10.0, -90.0) == 6880.0
        zero_y = quick_annual_yield_kwh(-0.0, 52.0)
        _assert_json_safe_and_no_neg_zero(zero_y)
        assert zero_y == 0.0

    @pytest.mark.parametrize("bad_cap", [*_BAD_FLOATS, -0.1, 1e307])
    def test_pv_rejects_invalid_capacity(self, bad_cap: Any) -> None:
        with pytest.raises(ValueError):
            run_forecast_pv(capacity_kw=bad_cap, latitude=52.0, country="NL")
        with pytest.raises(ValueError):
            quick_annual_yield_kwh(capacity_kw=bad_cap, latitude=52.0)

    @pytest.mark.parametrize("bad_lat", [*_BAD_FLOATS, -90.1, 90.1])
    def test_pv_rejects_invalid_latitude(self, bad_lat: Any) -> None:
        with pytest.raises(ValueError):
            run_forecast_pv(capacity_kw=10.0, latitude=bad_lat, country="NL")
        with pytest.raises(ValueError):
            quick_annual_yield_kwh(capacity_kw=10.0, latitude=bad_lat)

    @pytest.mark.parametrize("bad_tilt", [*_BAD_FLOATS, -0.1, 90.1])
    def test_pv_rejects_invalid_tilt(self, bad_tilt: Any) -> None:
        with pytest.raises(ValueError):
            run_forecast_pv(
                capacity_kw=10.0, latitude=52.0, country="NL", tilt=bad_tilt
            )

    @pytest.mark.parametrize("bad_az", [*_BAD_FLOATS, -0.1, 360.1])
    def test_pv_rejects_invalid_azimuth(self, bad_az: Any) -> None:
        with pytest.raises(ValueError):
            run_forecast_pv(
                capacity_kw=10.0, latitude=52.0, country="NL", azimuth=bad_az
            )

    @pytest.mark.parametrize("bad_country", ["", "  ", None, 42, True])
    def test_pv_rejects_invalid_country(self, bad_country: Any) -> None:
        with pytest.raises(ValueError):
            run_forecast_pv(capacity_kw=10.0, latitude=52.0, country=bad_country)

    @pytest.mark.parametrize(
        "bad_temps",
        [
            [],
            [10.0] * 24,
            "10.0",
            b"123",
            [10.0] * 8759 + [float("nan")],
            [10.0] * 8759 + [float("inf")],
            [10.0] * 8759 + [True],
            [-1e308] * 8760,
        ],
    )
    def test_pv_rejects_invalid_hourly_temps(self, bad_temps: Any) -> None:
        with pytest.raises(ValueError):
            run_forecast_pv(
                capacity_kw=10.0,
                latitude=52.0,
                country="NL",
                hourly_temps=bad_temps,
            )

    @pytest.mark.parametrize(
        "bad_cfg",
        [
            "not-a-dict",
            {"forecast_pv": "not-a-dict"},
            {"forecast_pv": {"system_loss": -0.01}},
            {"forecast_pv": {"system_loss": 1.01}},
            {"forecast_pv": {"system_loss": True}},
            {"forecast_pv": {"system_loss": float("nan")}},
            {"forecast_pv": {"uncertainty": -0.01}},
            {"forecast_pv": {"uncertainty": 1.01}},
            {"forecast_pv": {"uncertainty": False}},
            {"forecast_pv": {"uncertainty": float("inf")}},
        ],
    )
    def test_pv_rejects_invalid_config(self, bad_cfg: Any) -> None:
        with pytest.raises(ValueError):
            run_forecast_pv(
                capacity_kw=10.0,
                latitude=52.0,
                country="NL",
                config=bad_cfg,
            )

    @pytest.mark.parametrize("bad_start", [-1, 8760, 10000, True, False, 1.5, "0"])
    def test_pv_168h_rejects_invalid_start_hour(self, bad_start: Any) -> None:
        with pytest.raises(ValueError):
            forecast_pv_168h(
                capacity_kw=10.0, latitude=52.0, country="NL", start_hour=bad_start
            )

    def test_pv_randomized_quick_yield_invariants(self) -> None:
        rng = random.Random(255)
        for _ in range(50):
            cap = rng.uniform(0.0, 5000.0)
            lat = rng.uniform(-90.0, 90.0)
            y = quick_annual_yield_kwh(cap, lat)
            _assert_json_safe_and_no_neg_zero(y)
            assert y >= 0.0
            assert quick_annual_yield_kwh(cap, lat) == quick_annual_yield_kwh(cap, -lat)


# ---------------------------------------------------------------------------
# 3. forecast_eda.py hardening tests
# ---------------------------------------------------------------------------


def _eda_rows(
    values: list[Any],
    *,
    start: datetime.datetime | None = None,
    step_minutes: int = 60,
    extra_fn: Any = None,
) -> list[dict[str, Any]]:
    base = start or datetime.datetime(2026, 1, 5, 0, 0, tzinfo=datetime.UTC)
    rows: list[dict[str, Any]] = []
    for i, val in enumerate(values):
        row: dict[str, Any] = {
            "timestamp": (
                base + datetime.timedelta(minutes=step_minutes * i)
            ).isoformat(),
            "load_kw": val,
        }
        if extra_fn is not None:
            row.update(extra_fn(i))
        rows.append(row)
    return rows


class TestForecastEdaHardening:
    def test_parsers_reject_bool_nan_inf_and_huge_ints(self) -> None:
        for bad in (
            None,
            True,
            False,
            float("nan"),
            float("inf"),
            float("-inf"),
            10**400,
            "nan",
            "inf",
            "abc",
        ):
            assert parse_finite_float(bad) is None
        assert parse_finite_float(-0.0) == 0.0
        assert math.copysign(1.0, parse_finite_float(-0.0) or 0.0) > 0.0
        assert parse_finite_float("-0.0") == 0.0
        assert parse_finite_float("42.5") == 42.5

        for bad_ts in (
            None,
            True,
            False,
            float("nan"),
            float("inf"),
            float("-inf"),
            10**400,
            "",
            "   ",
            "not-a-date",
            1e30,
        ):
            assert parse_wallclock_timestamp(bad_ts) is None

        # Valid unix seconds, ms, datetime object, and strptime fallback formats
        dt_sec = parse_wallclock_timestamp(1_700_000_000)
        dt_ms = parse_wallclock_timestamp(1_700_000_000_000)
        assert dt_sec is not None and dt_sec == dt_ms
        dt_obj = datetime.datetime(2026, 1, 1, 12, 0)
        assert parse_wallclock_timestamp(dt_obj) is dt_obj
        assert parse_wallclock_timestamp("2026-01-01") is not None

    def test_format_helpers_and_numeric_edge_helpers(self) -> None:
        assert _format_resolution(0.0) == "unknown"
        assert _format_resolution(-10.0) == "unknown"
        assert _format_resolution(float("nan")) == "unknown"
        assert _format_resolution(float("inf")) == "unknown"
        assert _format_resolution(900.0) == "15m"
        assert _format_resolution(1800.0) == "30m"
        assert _format_resolution(3600.0) == "1h"
        assert _format_resolution(86400.0) == "1d"
        assert _format_resolution(300.0) == "5m"
        assert _format_resolution(7200.0) == "2h"
        assert _format_resolution(3 * 86400.0) == "3d"

        t0 = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
        assert _format_duration(t0, t0 + datetime.timedelta(hours=5)) == "5 hours"
        assert _format_duration(t0, t0 + datetime.timedelta(days=1)) == "1 day"
        assert _format_duration(t0, t0 + datetime.timedelta(days=10)) == "10 days"
        assert _format_duration(t0, t0 + datetime.timedelta(days=400)) == "1.1 years"

        assert _round(float("nan")) == 0.0
        assert _round(float("inf")) == 0.0
        assert _round(-1e-9) == 0.0
        assert math.copysign(1.0, _round(-1e-9)) > 0.0
        assert _round_or_none(float("nan")) is None
        assert _round_or_none(float("inf")) is None
        assert _round_or_none(-1e-9) == 0.0

        empty = np.array([], dtype=float)
        m_e, s_e = _safe_mean_and_std(empty)
        assert math.isnan(m_e) and math.isnan(s_e)
        assert _safe_mean_and_std(np.array([0.0, 0.0])) == (0.0, 0.0)
        assert _safe_mean_and_std(np.array([5.0, 5.0, 5.0])) == (5.0, 0.0)
        assert all(math.isnan(v) for v in _safe_percentiles(empty, (10.0, 90.0)))
        assert _safe_percentiles(np.array([0.0, 0.0]), (10.0, 90.0)) == [0.0, 0.0]
        assert _safe_pearson(np.array([1.0]), np.array([1.0])) == 0.0
        assert _safe_pearson(np.array([0.0, 0.0]), np.array([1.0, 2.0])) == 0.0
        assert (
            _safe_pearson(np.array([5.0, 5.0, 5.0]), np.array([1.0, 2.0, 3.0])) == 0.0
        )
        assert np.all(np.isnan(_group_means(np.array([], dtype=np.int64), empty, 3)))
        assert _hourly_acf(np.array([0.0]), np.array([1.0]), 3600.0) == []
        assert (
            _hourly_acf(np.array([0.0, 3600.0]), np.array([1.0, 2.0]), float("nan"))
            == []
        )

    def test_eda_rejects_invalid_top_level_arguments(self) -> None:
        with pytest.raises(ValueError):
            calculate_forecast_eda("not-a-list", "y", "ts")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            calculate_forecast_eda([123], "y", "ts")  # type: ignore[list-item]
        with pytest.raises(ValueError):
            calculate_forecast_eda([], 123, "ts")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            calculate_forecast_eda([], "y", True)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            calculate_forecast_eda([], "y", "ts", series_id_column=99)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            detect_timestamp_column([], "not-a-list")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            detect_numeric_columns([], [123], set())  # type: ignore[list-item]

    def test_eda_missing_nan_inf_bool_and_huge_int_values_handled_gracefully(
        self,
    ) -> None:
        rows = _eda_rows(
            [
                10.0,
                float("nan"),
                float("inf"),
                float("-inf"),
                True,
                False,
                10**400,
                None,
                "bad",
                20.0,
                30.0,
                40.0,
            ],
            extra_fn=lambda i: {"flag": i % 2 == 0, "temp": 5.0 + i},
        )
        # Also add a bad timestamp row and a duplicate timestamp row
        rows.append({"timestamp": True, "load_kw": 15.0, "flag": True, "temp": 10.0})
        rows.append(
            {"timestamp": 10**400, "load_kw": 15.0, "flag": False, "temp": 10.0}
        )
        rows.append(dict(rows[0]))

        snapshot = copy.deepcopy(rows)
        res = calculate_forecast_eda(rows, "load_kw", "timestamp")
        assert rows == snapshot
        _assert_json_safe_and_no_neg_zero(res)

        assert res["quality"]["parse_failures"] == 2
        assert res["duplicate_timestamps"] == 1
        assert res["quality"]["missing_values"] == 8
        # Boolean 'flag' column must NOT be detected as numeric
        assert "flag" not in res["numeric_columns"]
        assert "temp" in res["numeric_columns"]

    def test_eda_all_unparseable_timestamps_and_all_missing_targets(self) -> None:
        bad_ts_rows: list[dict[str, Any]] = [
            {"timestamp": True, "load_kw": 1.0},
            {"timestamp": float("nan"), "load_kw": 2.0},
            {"timestamp": "garbage", "load_kw": 3.0},
        ]
        res_bad = calculate_forecast_eda(bad_ts_rows, "load_kw", "timestamp")
        _assert_json_safe_and_no_neg_zero(res_bad)
        assert res_bad["quality"]["parse_failures"] == 3
        assert res_bad["missing_percentage"] == 100.0
        assert res_bad["analysis"] is None

        all_nan_rows = _eda_rows([float("nan"), float("inf"), None, True])
        res_nan = calculate_forecast_eda(all_nan_rows, "load_kw", "timestamp")
        _assert_json_safe_and_no_neg_zero(res_nan)
        assert res_nan["missing_percentage"] == 100.0
        assert res_nan["analysis"] is None
        assert res_nan["daily_overview"][0]["mean"] is None

    def test_eda_extreme_floats_1e300_and_1e308_no_overflow_or_nan(self) -> None:
        # Extreme values spanning opposite signs (-1.5e308 to +1.5e308)
        values = [(-1.5e308 if i % 2 == 0 else 1.5e308) for i in range(72)]
        rows = _eda_rows(
            values,
            extra_fn=lambda i: {"feat": (1e300 if i % 2 == 0 else 2e300)},
        )
        res = calculate_forecast_eda(rows, "load_kw", "timestamp")
        _assert_json_safe_and_no_neg_zero(res)
        assert res["analysis"] is not None
        assert res["analysis"]["summary"]["std"] > 0.0
        assert len(res["analysis"]["histogram"]["edges"]) == 31
        assert len(res["analysis"]["acf"]) > 0
        assert len(res["correlations"]) == 1
        assert abs(res["correlations"][0]["correlation"]) == pytest.approx(
            1.0, abs=1e-3
        )

    @pytest.mark.parametrize(
        "values",
        [
            [1e15] * 30,
            [1e16] * 30,
            [1e300] * 30,
            [1.5e308] * 30,
            [1e16, 1e16 + 2.0] * 30,
        ],
    )
    def test_eda_constant_or_narrow_large_floats_histogram_safe(
        self, values: list[float]
    ) -> None:
        rows = _eda_rows(values)
        res = calculate_forecast_eda(rows, "load_kw", "timestamp")
        _assert_json_safe_and_no_neg_zero(res)
        assert res["analysis"] is not None
        hist = res["analysis"]["histogram"]
        assert sum(hist["counts"]) == len(values)
        assert len(hist["edges"]) == len(hist["counts"]) + 1
        assert hist["edges"][0] <= hist["edges"][-1]

    def test_eda_fsum_cancellation_precision_in_daily_and_summary(self) -> None:
        # On a single day: [1e16, 1.0, -1e16] -> naive sum gives 0.0, fsum gives 1/3
        rows = _eda_rows([1e16, 1.0, -1e16])
        res = calculate_forecast_eda(rows, "load_kw", "timestamp")
        _assert_json_safe_and_no_neg_zero(res)
        assert res["daily_overview"][0]["mean"] == pytest.approx(1.0 / 3.0, abs=1e-4)
        assert res["analysis"]["summary"]["mean"] == pytest.approx(1.0 / 3.0, abs=1e-4)

    def test_eda_constant_series_and_weekly_seasonality_and_multi_series(self) -> None:
        # Constant series -> zero std, zero outliers, zero ACF, no correlations
        const_rows = _eda_rows(
            [42.0] * 72,
            extra_fn=lambda i: {"const_feat": 7.0, "varying_feat": float(i)},
        )
        res_const = calculate_forecast_eda(const_rows, "load_kw", "timestamp")
        _assert_json_safe_and_no_neg_zero(res_const)
        assert res_const["analysis"]["summary"]["std"] == 0.0
        assert res_const["outlier_count"] == 0
        assert res_const["daily_seasonality"] is False
        assert res_const["correlations"] == []
        assert all(p["value"] == 0.0 for p in res_const["analysis"]["acf"])

        # Weekly seasonality (> 2 * 168 = 336 hours -> use 400 hours)
        weekly_vals = [
            50.0
            + 20.0 * math.sin(2.0 * math.pi * i / 24.0)
            + 30.0 * math.sin(2.0 * math.pi * i / 168.0)
            for i in range(400)
        ]
        weekly_rows = _eda_rows(weekly_vals)
        res_week = calculate_forecast_eda(weekly_rows, "load_kw", "timestamp")
        _assert_json_safe_and_no_neg_zero(res_week)
        assert res_week["daily_seasonality"] is True
        assert res_week["weekly_seasonality"] is True
        assert len(res_week["detected_seasonality"]) == 2

        # Multi-series with series_id_column & auto-column resolution
        multi_rows = _eda_rows(
            [1.0, 2.0, 3.0, 4.0], extra_fn=lambda i: {"sid": f"s{i % 2}"}
        )
        res_multi = calculate_forecast_eda(
            multi_rows,
            target_column=None,
            timestamp_column=None,
            series_id_column="sid",
        )
        _assert_json_safe_and_no_neg_zero(res_multi)
        assert res_multi["series_count"] == 2
        assert res_multi["target_column"] == "load_kw"
        assert res_multi["timestamp_column"] == "timestamp"

        # resolve_forecast_columns with datetime objects directly
        dt_rows = [
            {"dt": datetime.datetime(2026, 1, 1, h), "val": float(h)} for h in range(5)
        ]
        t_col, ts_col, num_cols = resolve_forecast_columns(dt_rows, None, None)
        assert ts_col == "dt"
        assert t_col == "val"
        assert num_cols == ["val"]

    def test_eda_randomized_fuzz_invariants(self) -> None:
        rng = random.Random(255)
        for _ in range(15):
            n = rng.randint(5, 120)
            vals: list[Any] = []
            for _ in range(n):
                r = rng.random()
                if r < 0.1:
                    vals.append(None)
                elif r < 0.15:
                    vals.append(float("nan"))
                elif r < 0.2:
                    vals.append(True)
                else:
                    vals.append(rng.uniform(-500.0, 500.0))
            rows = _eda_rows(
                vals,
                extra_fn=lambda i: {
                    "aux": rng.uniform(-100.0, 100.0) if i % 7 else None
                },
            )
            res = calculate_forecast_eda(rows, "load_kw", "timestamp")
            _assert_json_safe_and_no_neg_zero(res)
            assert 0.0 <= res["missing_percentage"] <= 100.0
            for c in res["correlations"]:
                assert -1.0 <= c["correlation"] <= 1.0


# ---------------------------------------------------------------------------
# 4. kpi_suite.py hardening tests
# ---------------------------------------------------------------------------


class TestKpiSuiteHardening:
    def test_reference_kpi_values_exact(self) -> None:
        # 24h uniform: demand=10, pv=6, import=4, export=2, charge=2, discharge=1, soc=10
        dispatch = _sample_dispatch(
            24,
            grid_import_kw=4.0,
            grid_export_kw=2.0,
            battery_charge_kw=2.0,
            battery_discharge_kw=1.0,
            battery_soc=10.0,
        )
        kpis = compute_full_kpi_suite(
            **_kpi_kwargs(
                dispatch=dispatch,
                pv_forecast_p50=[6.0] * 24,
                demand_forecast=[10.0] * 24,
                tariffs_import=[0.30] * 24,
                tariffs_export=[0.10] * 24,
                capex_eur=10_000.0,
                discount_rate=0.0,
                country="NL",
                solve_time_s=1.236,
                forecast_mape_pct=5.556,
            )
        )
        _assert_json_safe_and_no_neg_zero(kpis)
        # import=96, export=48, demand=240, pv=144
        assert kpis["grid_import_kwh"] == 96.0
        assert kpis["grid_export_kwh"] == 48.0
        assert kpis["peak_import_kw"] == 4.0
        assert kpis["self_sufficiency_pct"] == 60.0
        assert kpis["self_consumption_pct"] == pytest.approx(66.67, abs=0.01)
        assert kpis["battery_cycles"] == 4.8  # 48 / 10
        assert kpis["end_of_day_soc_pct"] == 100.0
        # total_cost = 96*0.30 - 48*0.10 = 28.8 - 4.8 = 24.0
        # baseline = 240*0.30 = 72.0, savings = 48.0 => 66.67%
        assert kpis["total_cost_eur"] == 24.0
        assert kpis["grid_savings_eur_pct"] == pytest.approx(66.67, abs=0.01)
        # annual_savings = 48 * 365 = 17520 => payback = 10000 / 17520 = 0.57
        assert kpis["simple_payback_years"] == pytest.approx(0.57, abs=0.01)
        # discount_rate=0, 10 years => npv = 17520 * 10 - 10000 = 165200
        assert kpis["npv_eur"] == 165200.0
        assert kpis["lcoe_eur_kwh"] == 0.1
        # CO2: 96 * 0.389 = 37.344 -> 37.34; savings = (240-96)*0.389 = 56.016 -> 56.02
        assert kpis["co2_emissions_kg"] == 37.34
        assert kpis["co2_savings_kg"] == 56.02
        assert kpis["renewable_share_pct"] == 60.0
        assert kpis["solve_time_s"] == 1.24
        assert kpis["forecast_mape_pct"] == 5.56

    def test_empty_dispatch_normalizes_neg_zero_and_still_validates(self) -> None:
        res = compute_full_kpi_suite(
            **_kpi_kwargs(
                dispatch=[],
                pv_forecast_p50=[],
                demand_forecast=[],
                tariffs_import=[],
                tariffs_export=[],
                capex_eur=0.0,
                solve_time_s=-0.0,
                forecast_mape_pct=0.0,
                transformer_capacity_kw=500.0,
            )
        )
        _assert_json_safe_and_no_neg_zero(res)
        assert res["npv_eur"] == 0.0
        assert math.copysign(1.0, res["npv_eur"]) > 0.0

        # Invalid args must still raise even when dispatch is empty
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(dispatch=[], capex_eur=float("nan")))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(dispatch=[], discount_rate=-1.0))

    def test_battery_soc_none_entries_do_not_crash(self) -> None:
        dispatch = _sample_dispatch(4, battery_soc=None)
        dispatch[1]["battery_soc"] = 20.0
        dispatch[3]["battery_soc"] = 10.0
        res = compute_full_kpi_suite(**_kpi_kwargs(dispatch=dispatch))
        _assert_json_safe_and_no_neg_zero(res)
        assert res["end_of_day_soc_pct"] == 50.0
        assert res["battery_cycles"] == pytest.approx(0.4, abs=0.01)

        # Last entry None -> both battery KPIs are None
        dispatch[3]["battery_soc"] = None
        res_none = compute_full_kpi_suite(**_kpi_kwargs(dispatch=dispatch))
        _assert_json_safe_and_no_neg_zero(res_none)
        assert res_none["battery_cycles"] is None
        assert res_none["end_of_day_soc_pct"] is None

    def test_fsum_cancellation_precision_and_negative_tariffs(self) -> None:
        # Large offsetting import/export costs cancel cleanly with math.fsum
        dispatch = [
            {"grid_import_kw": 1e16, "grid_export_kw": 0.0},
            {"grid_import_kw": 1.0, "grid_export_kw": 0.0},
            {"grid_import_kw": 0.0, "grid_export_kw": 1e16},
        ]
        res = compute_full_kpi_suite(
            **_kpi_kwargs(
                dispatch=dispatch,
                pv_forecast_p50=[0.0, 0.0, 0.0],
                demand_forecast=[1.0, 1.0, 1.0],
                tariffs_import=[1.0, 1.0, 1.0],
                tariffs_export=[1.0, 1.0, 1.0],
                capex_eur=0.0,
            )
        )
        _assert_json_safe_and_no_neg_zero(res)
        assert res["total_cost_eur"] == 1.0

        # Negative day-ahead tariffs are valid in European markets
        neg_res = compute_full_kpi_suite(
            **_kpi_kwargs(
                tariffs_import=[-0.05] * 24,
                tariffs_export=[-0.02] * 24,
            )
        )
        _assert_json_safe_and_no_neg_zero(neg_res)
        assert neg_res["total_cost_eur"] < 0.0

    def test_large_discount_rate_and_large_npv_horizon_branches(self) -> None:
        # Huge discount_rate overflows (1+r)**year -> gracefully stops discounting
        res_huge_dr = compute_full_kpi_suite(
            **_kpi_kwargs(
                discount_rate=1e100, config={"kpi": {"npv_horizon_years": 25}}
            )
        )
        _assert_json_safe_and_no_neg_zero(res_huge_dr)
        assert res_huge_dr["npv_eur"] == -10_000.0

        # Very long horizon triggers O(1) closed-form annuity path
        res_long_h = compute_full_kpi_suite(
            **_kpi_kwargs(
                discount_rate=0.05, config={"kpi": {"npv_horizon_years": 20_000}}
            )
        )
        _assert_json_safe_and_no_neg_zero(res_long_h)
        assert res_long_h["npv_eur"] > 0.0

        # Tiny discount rates with long horizon must avoid catastrophic cancellation
        res_undiscounted = compute_full_kpi_suite(
            **_kpi_kwargs(
                discount_rate=0.0, config={"kpi": {"npv_horizon_years": 20_000}}
            )
        )
        res_tiny_20 = compute_full_kpi_suite(
            **_kpi_kwargs(
                discount_rate=1e-20, config={"kpi": {"npv_horizon_years": 20_000}}
            )
        )
        res_tiny_12 = compute_full_kpi_suite(
            **_kpi_kwargs(
                discount_rate=1e-12, config={"kpi": {"npv_horizon_years": 20_000}}
            )
        )
        _assert_json_safe_and_no_neg_zero(res_tiny_20)
        _assert_json_safe_and_no_neg_zero(res_tiny_12)
        assert res_tiny_20["npv_eur"] == pytest.approx(
            res_undiscounted["npv_eur"], rel=1e-9
        )
        assert res_tiny_12["npv_eur"] <= res_undiscounted["npv_eur"]
        assert res_tiny_12["npv_eur"] == pytest.approx(
            res_undiscounted["npv_eur"], rel=1e-6
        )

        # Very large finite horizon overflowing horizon * log1p(r) converges to perpetuity
        res_perp = compute_full_kpi_suite(
            **_kpi_kwargs(
                discount_rate=0.05,
                config={"kpi": {"npv_horizon_years": 10**308}},
            )
        )
        _assert_json_safe_and_no_neg_zero(res_perp)
        assert res_perp["npv_eur"] == pytest.approx(res_long_h["npv_eur"], rel=1e-9)

        # Config with empty kpi section falls back to default 10 years
        res_empty_cfg = compute_full_kpi_suite(**_kpi_kwargs(config={}))
        _assert_json_safe_and_no_neg_zero(res_empty_cfg)

    def test_caller_payload_immutability(self) -> None:
        kwargs = _kpi_kwargs(config={"kpi": {"npv_horizon_years": 15}})
        snapshot = copy.deepcopy(kwargs)
        compute_full_kpi_suite(**kwargs)
        assert kwargs == snapshot

    @pytest.mark.parametrize("bad_val", [*_BAD_FLOATS, -1.0])
    def test_rejects_invalid_scalar_parameters(self, bad_val: Any) -> None:
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(capex_eur=bad_val))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(discount_rate=bad_val))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(solve_time_s=bad_val))
        if bad_val is not None:
            with pytest.raises(ValueError):
                compute_full_kpi_suite(**_kpi_kwargs(forecast_mape_pct=bad_val))
            with pytest.raises(ValueError):
                compute_full_kpi_suite(**_kpi_kwargs(transformer_capacity_kw=bad_val))

    @pytest.mark.parametrize("bad_int", [0, -5, True, False, 10.5, "10", None, 10**400])
    def test_rejects_invalid_lifetime_and_npv_horizon(self, bad_int: Any) -> None:
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(project_lifetime_years=bad_int))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(
                **_kpi_kwargs(config={"kpi": {"npv_horizon_years": bad_int}})
            )

    @pytest.mark.parametrize("bad_str", ["", "   ", None, 123, True])
    def test_rejects_invalid_country_and_algorithm(self, bad_str: Any) -> None:
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(country=bad_str))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(algorithm=bad_str))
        with pytest.raises(ValueError):
            _emission_factor(bad_str)

    @pytest.mark.parametrize(
        "bad_dispatch",
        [
            "not-a-list",
            [123],
            [{"grid_import_kw": -1.0}],
            [{"grid_import_kw": float("nan")}],
            [{"grid_import_kw": True}],
            [{"grid_import_kw": None}],
            [{"grid_export_kw": float("inf")}],
            [{"battery_charge_kw": -0.1}],
            [{"battery_discharge_kw": False}],
            [{"battery_soc": -1.0}],
            [{"battery_soc": float("nan")}],
        ],
    )
    def test_rejects_invalid_dispatch_payloads(self, bad_dispatch: Any) -> None:
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(dispatch=bad_dispatch))

    def test_rejects_invalid_sequences_and_configs_and_overflows(self) -> None:
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(pv_forecast_p50="bad"))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(pv_forecast_p50=[-1.0]))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(demand_forecast=[float("nan")]))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(tariffs_import=[float("inf")]))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(tariffs_export=[True]))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(config="bad"))
        with pytest.raises(ValueError):
            compute_full_kpi_suite(**_kpi_kwargs(config={"kpi": "bad"}))

        # Overflow guards in summation, multiplication, and division
        with pytest.raises(ValueError):
            compute_full_kpi_suite(
                **_kpi_kwargs(
                    dispatch=[{"grid_import_kw": 1e308}, {"grid_import_kw": 1e308}],
                )
            )
        with pytest.raises(ValueError):
            compute_full_kpi_suite(
                **_kpi_kwargs(
                    dispatch=[{"grid_import_kw": 1e300}],
                    tariffs_import=[1e20],
                )
            )
        with pytest.raises(ValueError):
            compute_full_kpi_suite(
                **_kpi_kwargs(
                    dispatch=[{"grid_import_kw": 0.0, "grid_export_kw": 0.0}],
                    demand_forecast=[1e-305],
                    tariffs_import=[1.0],
                    capex_eur=1e300,
                )
            )
        with pytest.raises(ValueError):
            _safe_div(1.0, 0.0, "zero_den")
        with pytest.raises(ValueError):
            _round2(float("inf"))
        with pytest.raises(ValueError):
            _round4(float("nan"))
        # savings_eur = baseline (1e308) - total_cost (-1e308) overflows to inf
        with pytest.raises(ValueError):
            compute_full_kpi_suite(
                **_kpi_kwargs(
                    dispatch=[{"grid_import_kw": 0.0, "grid_export_kw": 1e308}],
                    demand_forecast=[1e308],
                    tariffs_import=[1.0],
                    tariffs_export=[1.0],
                    capex_eur=0.0,
                )
            )

    def test_kpi_randomized_fuzz_invariants(self) -> None:
        rng = random.Random(255)
        for _ in range(40):
            n = rng.randint(1, 72)
            dispatch = [
                {
                    "grid_import_kw": rng.uniform(0.0, 50.0),
                    "grid_export_kw": rng.uniform(0.0, 30.0),
                    "battery_charge_kw": rng.uniform(0.0, 10.0),
                    "battery_discharge_kw": rng.uniform(0.0, 10.0),
                    "battery_soc": rng.uniform(0.0, 40.0)
                    if rng.random() > 0.1
                    else None,
                }
                for _ in range(n)
            ]
            res = compute_full_kpi_suite(
                dispatch=dispatch,
                pv_forecast_p50=[rng.uniform(0.0, 30.0) for _ in range(n)],
                demand_forecast=[rng.uniform(0.0, 50.0) for _ in range(n)],
                tariffs_import=[rng.uniform(-0.1, 0.5) for _ in range(n)],
                tariffs_export=[rng.uniform(-0.05, 0.3) for _ in range(n)],
                capex_eur=rng.uniform(0.0, 100_000.0),
                discount_rate=rng.uniform(0.0, 0.2),
                project_lifetime_years=rng.randint(1, 30),
                country=rng.choice(["NL", "SE", "BE", "DE"]),
                algorithm="milp",
                solve_time_s=rng.uniform(0.0, 10.0),
                forecast_mape_pct=rng.uniform(0.0, 50.0)
                if rng.random() > 0.3
                else None,
            )
            _assert_json_safe_and_no_neg_zero(res)
            assert 0.0 <= res["self_sufficiency_pct"] <= 100.0
            assert 0.0 <= res["self_consumption_pct"] <= 100.0
            assert 0.0 <= res["renewable_share_pct"] <= 100.0
            assert res["grid_import_kwh"] >= 0.0
            assert res["grid_export_kwh"] >= 0.0
            assert res["peak_import_kw"] >= 0.0
            assert res["co2_emissions_kg"] >= 0.0
            if res["battery_cycles"] is not None:
                assert res["battery_cycles"] >= 0.0
            if res["end_of_day_soc_pct"] is not None:
                assert 0.0 <= res["end_of_day_soc_pct"] <= 100.0
