"""Integration tests for /api/v1/conformal-calibration/* endpoints."""

from __future__ import annotations

import math
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.user import User
from app.repositories import experiment_repository


def _pv_payload(n_steps: int = 120) -> dict[str, object]:
    clear_sky: list[float] = []
    point: list[float] = []
    actual: list[float] = []
    for t in range(n_steps):
        hour = t % 24
        if 6 <= hour <= 18:
            cs = round(35.0 * math.sin(math.pi * (hour - 6) / 12.0), 4)
            fc = round(cs * 0.86, 4)
            act = round(max(0.0, min(cs, cs * (0.86 - 0.1 * math.sin(t * 0.6)))), 4)
        else:
            cs = 0.0
            fc = 0.2 if hour == 3 else 0.0
            act = 0.0
        clear_sky.append(cs)
        point.append(fc)
        actual.append(act)
    return {
        "series_kind": "pv",
        "actual_kw": actual,
        "point_forecast_kw": point,
        "clear_sky_kw": clear_sky,
        "alpha": 0.10,
        "calibration_window": 48,
        "enbpi_window": 24,
    }


def _load_payload(n_steps: int = 144) -> dict[str, object]:
    point: list[float] = []
    actual: list[float] = []
    for t in range(n_steps):
        hour = t % 24
        base = 60.0 + 18.0 * math.sin(2.0 * math.pi * (hour - 6) / 24.0)
        err = 1.6 * math.sin(t * 1.1) + 0.8 * math.cos(t * 0.7)
        point.append(round(base, 4))
        actual.append(round(max(0.0, base + err), 4))
    return {
        "series_kind": "load",
        "actual_kw": actual,
        "point_forecast_kw": point,
        "alpha": 0.10,
        "calibration_window": 48,
        "enbpi_window": 24,
        "gamma_base": 0.05,
        "gamma_drift_boost": 0.15,
        "shift_step": 72,
        "variance_multiplier": 3.5,
        "bias_shift_kw": 7.5,
    }


def _lec_hierarchy_payload() -> dict[str, object]:
    children = {
        "district": ["feeder_a", "feeder_b"],
        "feeder_a": ["b1", "b2"],
        "feeder_b": ["b3", "b4"],
    }
    base_forecasts = {
        "district": [112.0, 128.0, 96.0, 62.0],
        "feeder_a": [54.0, 62.0, 48.0, 16.0],
        "feeder_b": [50.0, 59.0, 45.0, 48.0],
        "b1": [28.0, 31.0, 24.0, 26.0],
        "b2": [24.0, 29.0, 22.0, -12.0],
        "b3": [25.0, 30.0, 21.0, 24.0],
        "b4": [23.0, 27.0, 22.0, 23.0],
    }
    residuals = {
        name: [
            round(0.9 * math.sin(t + i) + 0.3 * math.cos(t * 2), 4) for t in range(20)
        ]
        for i, name in enumerate(base_forecasts)
    }
    return {
        "hierarchy": {"children": children},
        "method": "mint_shrink",
        "base_forecasts": base_forecasts,
        "residuals": residuals,
        "non_negative": True,
        "confidence_levels": [0.9],
        "quantiles": [0.1, 0.5, 0.9],
    }


@pytest.mark.asyncio
async def test_load_pv_aci_endpoint_pv_physics(auth_client: AsyncClient) -> None:
    resp = await auth_client.post(
        "/api/v1/conformal-calibration/load-pv-aci",
        json=_pv_payload(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["physics_audit"]["nighttime_steps_count"] > 0
    assert body["physics_audit"]["nighttime_zero_collapse_ok"] is True
    assert body["physics_audit"]["clear_sky_ceiling_ok"] is True
    assert body["physics_audit"]["non_negative_ok"] is True
    assert body["physics_audit"]["quantile_crossings_count"] == 0
    assert body["residual_drift_summary"]["verdict"] in ("stable", "warning", "drift")


@pytest.mark.asyncio
async def test_regime_shift_backtest_endpoint_beats_baseline(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.post(
        "/api/v1/conformal-calibration/regime-shift-backtest",
        json=_load_payload(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["post_shift_deltas"]["post_shift_abs_ace_reduction"] > 0.0
    assert body["post_shift_deltas"]["post_shift_winkler_reduction"] > 0.0
    assert body["strategies"]["drift_coupled_aci"]["metrics"]["drift_boost_steps"] > 0


@pytest.mark.asyncio
async def test_hierarchical_reconciliation_endpoint(auth_client: AsyncClient) -> None:
    resp = await auth_client.post(
        "/api/v1/conformal-calibration/hierarchical-reconciliation",
        json=_lec_hierarchy_payload(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["coherence"]["reconciled_max_incoherence"] < 1e-9
    assert body["coherence"]["is_coherent"] is True
    assert body["non_negative_projected_horizons"] >= 1
    assert "0.9" in body["prediction_intervals"]
    assert set(body["base_by_series"].keys()) == set(body["series_names"])


@pytest.mark.asyncio
async def test_experiment_hydration_and_idor_404(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    # Look up auth_client's user row
    email = getattr(auth_client, "_test_user_email")
    user_res = await db.execute(select(User).where(User.email == email))
    owner = user_res.scalar_one()

    forecast_rows = [
        {
            "timestamp": f"2026-06-01T{i % 24:02d}:00:00Z",
            "actual": round(40.0 + 10.0 * math.sin(i * 0.3) + 1.2 * math.cos(i), 3),
            "forecasted": round(40.0 + 10.0 * math.sin(i * 0.3), 3),
        }
        for i in range(84)
    ]
    exp = await experiment_repository.create_experiment(
        db,
        created_by=owner.id,
        environment_id=None,
        name="Owned Load Forecast",
        engine_id="ezcross",
        service="forecasting",
        dataset_id=None,
        target_column="load_kw",
        baseline_column=None,
        covariate_columns=[],
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
    )
    await experiment_repository.update_experiment_results(
        db, exp, {"forecastRows": forecast_rows}
    )

    # Owner hydrates successfully
    own_resp = await auth_client.post(
        "/api/v1/conformal-calibration/load-pv-aci",
        json={
            "series_kind": "load",
            "experiment_id": exp.id,
            "calibration_window": 24,
        },
    )
    assert own_resp.status_code == 200, own_resp.text
    own_body = own_resp.json()
    assert own_body["hydrated_from_experiment"]["id"] == exp.id
    assert own_body["hydrated_from_experiment"]["rows_extracted"] == 84

    # Empty experiment owned by same user -> 422 (never fabricates fake series)
    empty_exp = await experiment_repository.create_experiment(
        db,
        created_by=owner.id,
        environment_id=None,
        name="Empty Forecast",
        engine_id="ezcross",
        service="forecasting",
        dataset_id=None,
        target_column="load_kw",
        baseline_column=None,
        covariate_columns=[],
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
    )
    empty_resp = await auth_client.post(
        "/api/v1/conformal-calibration/load-pv-aci",
        json={"series_kind": "load", "experiment_id": empty_exp.id},
    )
    assert empty_resp.status_code == 422

    # Second distinct user requesting owner's experiment_id -> 404 (no IDOR oracle)
    other_email = f"other-{uuid.uuid4().hex[:8]}@example.com"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": other_email,
                "password": "testpassword123",
                "name": "Other User",
            },
        )
        assert reg.status_code == 201
        other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        idor_resp = await other_client.post(
            "/api/v1/conformal-calibration/load-pv-aci",
            headers=other_headers,
            json={"series_kind": "load", "experiment_id": exp.id},
        )
        assert idor_resp.status_code == 404

        missing_resp = await other_client.post(
            "/api/v1/conformal-calibration/load-pv-aci",
            headers=other_headers,
            json={"series_kind": "load", "experiment_id": 999999},
        )
        assert missing_resp.status_code == 404


@pytest.mark.asyncio
async def test_strict_json_non_finite_extra_fields_and_auth(
    auth_client: AsyncClient,
    client: AsyncClient,
) -> None:
    # 1. Raw unquoted JSON NaN / Infinity / -Infinity -> 422 (NEVER 500)
    for token in ("NaN", "Infinity", "-Infinity"):
        raw_body = (
            '{"series_kind":"load","actual_kw":['
            + token
            + ","
            + ",".join(["10.0"] * 23)
            + '],"point_forecast_kw":['
            + ",".join(["10.0"] * 24)
            + "]}"
        )
        resp = await auth_client.post(
            "/api/v1/conformal-calibration/load-pv-aci",
            content=raw_body.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422, (
            f"Expected 422 for {token}, got {resp.status_code}: {resp.text}"
        )

    # 2. Extra unknown JSON field -> 422
    bad_extra = _pv_payload()
    bad_extra["unexpected_field"] = 123
    extra_resp = await auth_client.post(
        "/api/v1/conformal-calibration/load-pv-aci",
        json=bad_extra,
    )
    assert extra_resp.status_code == 422

    # 3. Hierarchical confidence_levels without residuals/base_covariance -> 422
    bad_hier = _lec_hierarchy_payload()
    bad_hier.pop("residuals")
    hier_resp = await auth_client.post(
        "/api/v1/conformal-calibration/hierarchical-reconciliation",
        json=bad_hier,
    )
    assert hier_resp.status_code == 422

    # 4. Unauthenticated request -> 401
    unauth_resp = await client.post(
        "/api/v1/conformal-calibration/load-pv-aci",
        json=_pv_payload(),
    )
    assert unauth_resp.status_code == 401
