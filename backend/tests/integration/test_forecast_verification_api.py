"""Integration tests for /api/v1/forecast-verification/* endpoints on digires_test."""

from __future__ import annotations

import math
import random
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import get_db
from app.main import app
from app.models.enums import ExperimentStatus
from app.models.experiment import Experiment
from app.models.forecast_actual import ForecastActual
from app.models.user import User
from tests.conftest import TestSession


async def _register_client(prefix: str) -> tuple[AsyncClient, str]:
    async def override_get_db() -> AsyncGenerator:  # type: ignore[return]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    email = f"{prefix}-{uuid.uuid4().hex[:8]}@example.com"
    resp = await c.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "testpassword123", "name": "Verify User"},
    )
    assert resp.status_code == 201, resp.text
    c.headers.update({"Authorization": f"Bearer {resp.json()['access_token']}"})
    return c, email


@pytest.mark.asyncio
async def test_forecast_verification_requires_authentication(
    client: AsyncClient,
) -> None:
    resp = await client.post(
        "/api/v1/forecast-verification/multivariate-score",
        json={"actuals": [[1.0]], "candidate_ensembles": [[[1.0], [2.0]]]},
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_multivariate_score_and_conformal_mint_endpoints(
    auth_client: AsyncClient,
) -> None:
    # 1. Multivariate Energy & Variogram Score endpoint
    mv_resp = await auth_client.post(
        "/api/v1/forecast-verification/multivariate-score",
        json={
            "actuals": [[10.0, 12.0], [8.0, 9.5], [14.0, 16.0]],
            "candidate_ensembles": [
                [[9.8, 11.7], [10.3, 12.2], [9.9, 12.1]],
                [[7.8, 9.3], [8.2, 9.7], [8.1, 9.6]],
                [[13.7, 15.8], [14.2, 16.3], [14.1, 15.9]],
            ],
            "baseline_ensembles": [
                [[12.5, 9.0], [7.5, 15.5], [13.0, 10.0]],
                [[11.0, 6.5], [5.5, 13.0], [10.5, 7.0]],
                [[17.0, 12.0], [11.5, 19.5], [16.5, 13.0]],
            ],
            "variogram_order_p": 0.5,
        },
    )
    assert mv_resp.status_code == 200, mv_resp.text
    mv_body = mv_resp.json()
    assert mv_body["baseline_delta"]["improved_on_energy_score"] is True
    assert mv_body["baseline_delta"]["improved_on_variogram_score"] is True

    # 2. Conformalized MinT endpoint
    rng = random.Random(123)
    cal_actuals: list[list[float]] = []
    cal_base: list[list[float]] = []
    for t in range(25):
        b1 = max(0.0, 1.0 + rng.expovariate(1.0) - 0.5)
        b2 = max(0.0, 0.8 + rng.expovariate(1.2) - 0.4)
        cal_actuals.append([b1 + b2, b1, b2])
        cal_base.append(
            [
                b1 + b2 + rng.gauss(0.0, 0.7),
                b1 + rng.gauss(0.0, 0.6),
                b2 + rng.gauss(0.0, 0.6),
            ]
        )
    test_actuals = [[1.5, 0.9, 0.6], [0.4, 0.2, 0.2], [2.1, 1.2, 0.9]]
    test_base = [[2.0, 0.3, 0.4], [0.1, -0.2, 0.1], [2.5, 1.0, 0.7]]

    cm_resp = await auth_client.post(
        "/api/v1/forecast-verification/conformal-mint",
        json={
            "hierarchy": {"children": {"LEC_PV": ["Bldg_A", "Bldg_B"]}},
            "calibration_base_forecasts": cal_base,
            "calibration_actuals": cal_actuals,
            "test_base_forecasts": test_base,
            "test_actuals": test_actuals,
            "alpha": 0.10,
            "method": "mint_shrink",
            "non_negative": True,
            "asymmetric_conformal": True,
        },
    )
    assert cm_resp.status_code == 200, cm_resp.text
    cm_body = cm_resp.json()
    assert cm_body["coherence"]["is_coherent"] is True
    assert cm_body["non_negative_violations_conformal"] == 0
    assert cm_body["series_names"] == ["LEC_PV", "Bldg_A", "Bldg_B"]


@pytest.mark.asyncio
async def test_coverage_backtest_and_dm_db_hydration_and_ownership_enforcement() -> (
    None
):
    owner_client, owner_email = await _register_client("fv-owner")
    other_client, _ = await _register_client("fv-other")

    try:
        async with TestSession() as db:
            owner = (
                await db.execute(select(User).where(User.email == owner_email))
            ).scalar_one()

            exp_cand = Experiment(
                created_by=owner.id,
                name="Calibrated Probabilistic Forecast",
                engine_id="chronos",
                service="forecasting",
                status=ExperimentStatus.COMPLETED,
                results={
                    "forecastRows": [
                        {
                            "timestamp": f"2026-06-01T{h:02d}:00:00Z",
                            "actual": 10.0 + (4.0 if h in (4, 14) else 0.0),
                            "forecasted": 10.2,
                            "p10": 8.0,
                            "p90": 12.0,
                        }
                        for h in range(20)
                    ]
                },
            )
            exp_base = Experiment(
                created_by=owner.id,
                name="Naive Persistence Forecast",
                engine_id="naive",
                service="forecasting",
                status=ExperimentStatus.COMPLETED,
                results={"metrics": {"rmse": 3.5}},
            )
            db.add_all([exp_cand, exp_base])
            await db.flush()

            t0 = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
            for h in range(16):
                ts = t0 + timedelta(hours=h)
                y = 15.0 + 2.0 * math.sin(h / 3.0)
                c_pred = y + (0.25 if h % 2 == 0 else -0.3)
                b_pred = y + (2.4 if h % 2 == 0 else -2.8)
                db.add(
                    ForecastActual(
                        experiment_id=exp_cand.id,
                        forecast_time=t0 - timedelta(hours=1),
                        valid_time=ts,
                        predicted_value=c_pred,
                        actual_value=y,
                        error=abs(c_pred - y),
                        model_id="candidate",
                    )
                )
                db.add(
                    ForecastActual(
                        experiment_id=exp_base.id,
                        forecast_time=t0 - timedelta(hours=1),
                        valid_time=ts,
                        predicted_value=b_pred,
                        actual_value=y,
                        error=abs(b_pred - y),
                        model_id="baseline",
                    )
                )
            await db.commit()
            cand_id = exp_cand.id
            base_id = exp_base.id

        # 1. Owner hydrates coverage backtest from Experiment.results
        cov_ok = await owner_client.post(
            "/api/v1/forecast-verification/coverage-backtest",
            json={"experiment_id": cand_id, "alpha": 0.10},
        )
        assert cov_ok.status_code == 200, cov_ok.text
        cov_body = cov_ok.json()
        assert cov_body["data_source"] == "database_experiment"
        assert cov_body["hydrated_experiment_id"] == cand_id
        assert cov_body["n_samples"] == 20
        assert cov_body["passes_cc"] is True

        # 2. Owner experiment lacking interval bounds returns 422 (never fabricates)
        cov_422 = await owner_client.post(
            "/api/v1/forecast-verification/coverage-backtest",
            json={"experiment_id": base_id, "alpha": 0.10},
        )
        assert cov_422.status_code == 422

        # 3. Foreign user requesting owner's experiment gets 404
        cov_404 = await other_client.post(
            "/api/v1/forecast-verification/coverage-backtest",
            json={"experiment_id": cand_id, "alpha": 0.10},
        )
        assert cov_404.status_code == 404

        # 4. Owner hydrates Diebold-Mariano from paired ForecastActual rows
        dm_ok = await owner_client.post(
            "/api/v1/forecast-verification/diebold-mariano",
            json={
                "candidate_experiment_id": cand_id,
                "baseline_experiment_id": base_id,
                "loss_fn": "mse",
                "horizon": 1,
            },
        )
        assert dm_ok.status_code == 200, dm_ok.text
        dm_body = dm_ok.json()
        assert dm_body["data_source"] == "database_experiments"
        assert dm_body["n_samples"] == 16
        assert dm_body["statistically_significant"] is True
        assert dm_body["winner"] == "candidate"

        # 5. Foreign user requesting owner's experiments in DM gets 404
        dm_404 = await other_client.post(
            "/api/v1/forecast-verification/diebold-mariano",
            json={
                "candidate_experiment_id": cand_id,
                "baseline_experiment_id": base_id,
                "loss_fn": "mse",
            },
        )
        assert dm_404.status_code == 404

        # 6. Strict Pydantic extra="forbid" returns 422
        extra_422 = await owner_client.post(
            "/api/v1/forecast-verification/diebold-mariano",
            json={
                "candidate_losses": [1.0, 2.0, 3.0],
                "baseline_losses": [2.0, 3.0, 4.0],
                "unknown_extra_field": True,
            },
        )
        assert extra_422.status_code == 422
    finally:
        await owner_client.aclose()
        await other_client.aclose()
        app.dependency_overrides.clear()
