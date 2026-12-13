"""Async DB integration tests for Forecast Champion/Challenger endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ExperimentStatus
from app.models.experiment import Experiment
from app.models.forecast_task import ForecastTask
from app.models.notification import Notification
from app.models.user import User


async def _get_user_by_email(db: AsyncSession, email: str) -> User:
    res = await db.execute(select(User).where(User.email == email))
    user = res.scalar_one()
    return user


async def _create_task_via_api(
    auth_client: AsyncClient,
    *,
    name: str = "Campus Load Champion Task",
) -> int:
    resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": name, "forecast_type": "electric_demand"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def _seed_completed_experiment(
    db: AsyncSession,
    *,
    user_id: int,
    task_id: int,
    algorithm: str,
    scores: dict[str, float],
    name: str | None = None,
    completed_at: datetime | None = None,
    status: ExperimentStatus = ExperimentStatus.COMPLETED,
    tournament_candidates: list[dict[str, object]] | None = None,
) -> Experiment:
    results: dict[str, object] = {
        "effective_config": {
            "requested_model_id": algorithm,
            "chosen_model_id": algorithm,
            "scores": scores,
        },
        "metrics": scores,
    }
    if tournament_candidates is not None:
        results["model_selection_report"] = {
            "primary_metric": "smape",
            "candidates": tournament_candidates,
        }

    exp = Experiment(
        created_by=user_id,
        forecast_task_id=task_id,
        name=name or f"Run - {algorithm}",
        engine_id="innova",
        service="forecasting",
        algorithm_ids=[algorithm],
        kpi_ids=list(scores.keys()),
        status=status,
        results=results,
        completed_at=completed_at or datetime.now(UTC),
    )
    db.add(exp)
    await db.commit()
    await db.refresh(exp)
    return exp


@pytest.mark.asyncio
async def test_champion_challenger_requires_auth(client: AsyncClient) -> None:
    assert (
        await client.get("/api/v1/forecasting/tasks/1/leaderboard")
    ).status_code == 401
    assert (
        await client.put(
            "/api/v1/forecasting/tasks/1/champion-policy",
            json={"primary_metric": "smape"},
        )
    ).status_code == 401
    assert (
        await client.post("/api/v1/forecasting/tasks/1/evaluate-challengers")
    ).status_code == 401
    assert (
        await client.post(
            "/api/v1/forecasting/tasks/1/promote",
            json={"experiment_id": 1, "algorithm": "ets"},
        )
    ).status_code == 401


@pytest.mark.asyncio
async def test_cross_user_idor_returns_404(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    # Create a second user directly (using password_hash) and own a ForecastTask.
    other_user = User(
        email=f"other-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="not-a-real-hash",
        name="Other Owner",
    )
    db.add(other_user)
    await db.commit()
    await db.refresh(other_user)

    other_task = ForecastTask(
        owner_id=other_user.id,
        name="Private Forecast Task",
        forecast_type="electric_demand",
    )
    db.add(other_task)
    await db.commit()
    await db.refresh(other_task)

    assert (
        await auth_client.get(f"/api/v1/forecasting/tasks/{other_task.id}/leaderboard")
    ).status_code == 404
    assert (
        await auth_client.put(
            f"/api/v1/forecasting/tasks/{other_task.id}/champion-policy",
            json={"primary_metric": "rmse"},
        )
    ).status_code == 404
    assert (
        await auth_client.post(
            f"/api/v1/forecasting/tasks/{other_task.id}/evaluate-challengers"
        )
    ).status_code == 404
    assert (
        await auth_client.post(
            f"/api/v1/forecasting/tasks/{other_task.id}/promote",
            json={"experiment_id": 1, "algorithm": "ets"},
        )
    ).status_code == 404


@pytest.mark.asyncio
async def test_policy_update_and_cron_validation(auth_client: AsyncClient) -> None:
    task_id = await _create_task_via_api(auth_client)

    # Initial leaderboard creates default policy.
    lb_resp = await auth_client.get(f"/api/v1/forecasting/tasks/{task_id}/leaderboard")
    assert lb_resp.status_code == 200
    body = lb_resp.json()
    assert body["policy"]["primary_metric"] == "smape"
    assert body["policy"]["min_improvement_pct"] == 2.0
    assert body["policy"]["auto_promote_enabled"] is True
    assert body["policy"]["retrain_cron"] is None

    # Update policy with valid cron.
    upd = await auth_client.put(
        f"/api/v1/forecasting/tasks/{task_id}/champion-policy",
        json={
            "primary_metric": "rmse",
            "min_improvement_pct": 3.5,
            "auto_promote_enabled": False,
            "retrain_cron": "0 2 * * *",
        },
    )
    assert upd.status_code == 200, upd.text
    pol = upd.json()
    assert pol["primary_metric"] == "rmse"
    assert pol["min_improvement_pct"] == 3.5
    assert pol["auto_promote_enabled"] is False
    assert pol["retrain_cron"] == "0 2 * * *"

    # Invalid cron is rejected with 422.
    bad_cron = await auth_client.put(
        f"/api/v1/forecasting/tasks/{task_id}/champion-policy",
        json={"retrain_cron": "not a valid cron"},
    )
    assert bad_cron.status_code == 422


@pytest.mark.asyncio
async def test_auto_promotion_threshold_manual_promote_rollback_and_history(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    user = await _get_user_by_email(db, auth_client._test_user_email)  # type: ignore[attr-defined]
    task_id = await _create_task_via_api(auth_client)

    now = datetime.now(UTC)
    exp_ets = await _seed_completed_experiment(
        db,
        user_id=user.id,
        task_id=task_id,
        algorithm="ets",
        scores={"smape": 10.0, "mae": 20.0, "rmse": 28.0, "r2": 0.78},
        completed_at=now - timedelta(hours=3),
    )

    # 1. First evaluation bootstraps ETS as champion and emits a notification.
    eval1 = await auth_client.post(
        f"/api/v1/forecasting/tasks/{task_id}/evaluate-challengers"
    )
    assert eval1.status_code == 200, eval1.text
    d1 = eval1.json()
    assert d1["promoted"] is True
    assert d1["promotion_event"]["new_algorithm"] == "ets"
    assert d1["promotion_event"]["new_experiment_id"] == exp_ets.id
    assert d1["leaderboard"]["policy"]["champion_algorithm"] == "ets"
    assert d1["leaderboard"]["policy"]["champion_metric_value"] == pytest.approx(10.0)
    assert d1["leaderboard"]["policy"]["last_evaluated_at"] is not None

    notif_res = await db.execute(
        select(Notification).where(
            Notification.user_id == user.id,
            Notification.type == "forecast.champion_promoted",
        )
    )
    assert len(list(notif_res.scalars().all())) == 1

    # 2. Challenger with only 1.0% improvement (10.0 -> 9.9) stays below 2.0% threshold -> no-op.
    await _seed_completed_experiment(
        db,
        user_id=user.id,
        task_id=task_id,
        algorithm="seasonal_naive",
        scores={"smape": 9.9, "mae": 19.5, "rmse": 27.5, "r2": 0.79},
        completed_at=now - timedelta(hours=2),
    )
    eval2 = await auth_client.post(
        f"/api/v1/forecasting/tasks/{task_id}/evaluate-challengers"
    )
    assert eval2.status_code == 200
    d2 = eval2.json()
    assert d2["promoted"] is False
    assert d2["promotion_event"] is None
    assert d2["leaderboard"]["policy"]["champion_algorithm"] == "ets"

    # 3. Challenger with 15% improvement (10.0 -> 8.5) triggers automatic promotion.
    exp_lgb = await _seed_completed_experiment(
        db,
        user_id=user.id,
        task_id=task_id,
        algorithm="lightgbm",
        scores={"smape": 8.5, "mae": 15.0, "rmse": 22.0, "r2": 0.89},
        completed_at=now - timedelta(hours=1),
    )
    eval3 = await auth_client.post(
        f"/api/v1/forecasting/tasks/{task_id}/evaluate-challengers"
    )
    assert eval3.status_code == 200
    d3 = eval3.json()
    assert d3["promoted"] is True
    assert d3["promotion_event"]["previous_algorithm"] == "ets"
    assert d3["promotion_event"]["new_algorithm"] == "lightgbm"
    assert d3["promotion_event"]["new_experiment_id"] == exp_lgb.id
    assert d3["promotion_event"]["improvement_pct"] == pytest.approx(15.0)
    assert d3["leaderboard"]["policy"]["champion_algorithm"] == "lightgbm"

    # 4. Manual rollback back to ETS records an immutable rollback event.
    rollback_resp = await auth_client.post(
        f"/api/v1/forecasting/tasks/{task_id}/promote",
        json={
            "experiment_id": exp_ets.id,
            "algorithm": "ets",
            "reason": "Rollback due to production latency spike",
            "trigger": "rollback",
        },
    )
    assert rollback_resp.status_code == 200, rollback_resp.text
    rb = rollback_resp.json()
    assert rb["promoted"] is True
    assert rb["promotion_event"]["trigger"] == "rollback"
    assert rb["promotion_event"]["previous_algorithm"] == "lightgbm"
    assert rb["promotion_event"]["new_algorithm"] == "ets"
    assert rb["leaderboard"]["policy"]["champion_algorithm"] == "ets"

    # 5. Full promotion audit history has all 3 events in reverse chronological order.
    lb_final = await auth_client.get(f"/api/v1/forecasting/tasks/{task_id}/leaderboard")
    assert lb_final.status_code == 200
    history = lb_final.json()["promotion_history"]
    assert len(history) == 3
    assert [ev["trigger"] for ev in history] == [
        "rollback",
        "auto_evaluate",
        "auto_evaluate",
    ]
    assert [ev["new_algorithm"] for ev in history] == ["ets", "lightgbm", "ets"]


@pytest.mark.asyncio
async def test_higher_is_better_r2_policy_and_auto_promote_disabled(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    user = await _get_user_by_email(db, auth_client._test_user_email)  # type: ignore[attr-defined]
    task_id = await _create_task_via_api(auth_client, name="R2 Ranking Task")

    # Configure higher-is-better R² policy with auto-promote disabled.
    upd = await auth_client.put(
        f"/api/v1/forecasting/tasks/{task_id}/champion-policy",
        json={
            "primary_metric": "r2",
            "min_improvement_pct": 5.0,
            "auto_promote_enabled": False,
        },
    )
    assert upd.status_code == 200

    await _seed_completed_experiment(
        db,
        user_id=user.id,
        task_id=task_id,
        algorithm="ets",
        scores={"smape": 12.0, "r2": 0.70},
    )
    exp_tide = await _seed_completed_experiment(
        db,
        user_id=user.id,
        task_id=task_id,
        algorithm="tide",
        scores={"smape": 9.0, "r2": 0.91},
    )

    # Auto-promote is disabled -> evaluates and ranks tide #1, but does NOT promote.
    eval_disabled = await auth_client.post(
        f"/api/v1/forecasting/tasks/{task_id}/evaluate-challengers"
    )
    assert eval_disabled.status_code == 200
    data = eval_disabled.json()
    assert data["promoted"] is False
    assert data["leaderboard"]["higher_is_better"] is True
    assert data["leaderboard"]["leaderboard"][0]["algorithm"] == "tide"
    assert data["leaderboard"]["policy"]["champion_algorithm"] is None

    # Manual promote succeeds even when auto_promote_enabled=False.
    promo = await auth_client.post(
        f"/api/v1/forecasting/tasks/{task_id}/promote",
        json={
            "experiment_id": exp_tide.id,
            "algorithm": "tide",
            "reason": "Approved by lead forecaster",
        },
    )
    assert promo.status_code == 200
    assert promo.json()["leaderboard"]["policy"]["champion_algorithm"] == "tide"
