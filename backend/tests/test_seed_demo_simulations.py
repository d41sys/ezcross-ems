"""Seeded demo simulations must store KPIs the way a real simulation run does."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.simulation import Simulation
from app.seed_demo import (
    _upsert_building,
    _upsert_environment,
    _upsert_scenarios,
    _upsert_user,
    _upsert_workspace,
)

_PCT_KEYS = ("self_consumption_pct", "self_sufficiency_pct")


async def _seed(db: AsyncSession) -> list[Simulation]:
    user = await _upsert_user(db)
    workspace = await _upsert_workspace(db, user)
    env = await _upsert_environment(db, user, workspace)
    building = await _upsert_building(db, env.id)
    await _upsert_scenarios(db, env.id, building.id)
    rows = await db.execute(select(Simulation).order_by(Simulation.id))
    return list(rows.scalars())


async def test_seeded_simulation_kpis_use_the_kpi_suite_percentages(
    db: AsyncSession,
) -> None:
    # The experiments table and SHAP task read self_*_pct on a 0-100 scale,
    # as written by compute_full_kpi_suite; fractions under SC/SS show "—".
    sims = await _seed(db)

    assert len(sims) == 2
    for sim in sims:
        assert sim.kpis is not None
        for key in _PCT_KEYS:
            assert 1.0 < sim.kpis[key] <= 100.0, (key, sim.kpis)
        assert sim.kpis["total_cost_eur"] > 0
        assert "SC" not in sim.kpis and "SS" not in sim.kpis


async def test_reseeding_repairs_legacy_seed_kpis(db: AsyncSession) -> None:
    sims = await _seed(db)
    for sim in sims:
        sim.kpis = {"SC": 0.698, "SS": 0.170, "Cost": 29800.0}
    await db.flush()

    sims = await _seed(db)

    for sim in sims:
        await db.refresh(sim)
        assert sim.kpis is not None
        assert set(_PCT_KEYS) <= sim.kpis.keys()
        assert "SC" not in sim.kpis
