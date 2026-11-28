"""Seed demo ForecastTask configurations for the Forecasting Workbench.

Creates four typed forecast tasks (one per forecast type) for the demo user,
binds them to the demo dataset, profiles them, and runs each once so the
/forecasting overview shows live data out of the box.

Run with: cd backend && python -m app.seed_forecast_tasks
"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.dataset import Dataset
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.forecast_task import ForecastTaskCreate
from app.services.forecast_task_service import (
    create_forecast_task,
    profile_forecast_task,
    run_forecast_task,
)


async def _get_demo_context(
    db: AsyncSession,
) -> tuple[User, Workspace | None, Dataset | None]:
    user = (
        await db.execute(select(User).where(User.email == "demo@digires.eu"))
    ).scalar_one_or_none()
    if user is None:
        raise RuntimeError(
            "demo@digires.eu not found. Run `python -m app.seed_demo` first."
        )
    ws = (
        await db.execute(
            select(Workspace).where(Workspace.owner_id == user.id).limit(1)
        )
    ).scalar_one_or_none()
    dataset = (
        await db.execute(select(Dataset).order_by(Dataset.id).limit(1))
    ).scalar_one_or_none()
    return user, ws, dataset


async def seed() -> None:
    engine = create_async_engine(settings.DATABASE_URL)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as db:
        user, ws, dataset = await _get_demo_context(db)

        # Idempotency: skip if any forecast tasks already exist for the demo user.
        from app.models.forecast_task import ForecastTask

        existing = (
            await db.execute(
                select(ForecastTask).where(ForecastTask.owner_id == user.id).limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            print("Forecast tasks already present; skipping.")
            return

        if ws is None:
            raise RuntimeError(
                "No workspace found for demo user. Run `python -m app.seed_demo` first."
            )

        specs: list[dict[str, Any]] = [
            {
                "name": "Building 1 Electric Demand",
                "forecast_type": "electric_demand",
                "target_column": "power_kw",
                "timestamp_column": "timestamp",
            },
            {
                "name": "Rooftop PV Generation",
                "forecast_type": "pv_generation",
                "target_column": "power_kw",
                "timestamp_column": "timestamp",
            },
            {
                "name": "Day-Ahead Market Price",
                "forecast_type": "market_price",
                "target_column": "price_eur",
                "timestamp_column": "timestamp",
            },
            {
                "name": "District Heat Demand",
                "forecast_type": "heat_demand",
                "target_column": "heat_kw",
                "timestamp_column": "timestamp",
            },
        ]

        created: list[Any] = []
        for spec in specs:
            payload = ForecastTaskCreate(
                workspace_id=ws.id if ws else None,
                name=spec["name"],
                forecast_type=spec["forecast_type"],
                historical_source={"kind": "upload", "datasetId": dataset.id}
                if dataset
                else {
                    "kind": "api",
                    "provider": "ioe",
                    "endpoint": "urn:ngsi-ld:Building:001",
                },
                dataset_id=dataset.id if dataset else None,
                target_column=spec["target_column"],
                timestamp_column=spec["timestamp_column"],
            )
            task = await create_forecast_task(db, user.id, payload)

            # Profile the bound dataset if available so freshness/EDA shows data.
            if dataset is not None and task.dataset_id:
                try:
                    from app.schemas.forecast_task import ProfileRequest

                    await profile_forecast_task(db, task.id, user.id, ProfileRequest())
                except Exception as exc:  # noqa: BLE001 — demo seed tolerates profile errors
                    print(f"  (profile skipped for task {task.id}: {exc})")
            # Run once so each task has a completed experiment attached.
            try:
                exp = await run_forecast_task(db, task.id, user.id)
                print(f"  task {task.id} '{task.name}' -> run EXP-{exp.id}")
            except Exception as exc:  # noqa: BLE001 — demo seed tolerates run errors
                print(f"  (run skipped for task {task.id}: {exc})")
            created.append(task)

        print(f"Seeded {len(created)} forecast tasks:")
        for t in created:
            print(f"  {t.id}: {t.name} [{t.forecast_type}]")


if __name__ == "__main__":
    asyncio.run(seed())
