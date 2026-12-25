"""O(1) SQL query-count, Redis batching, and endpoint-layering regression tests.

Proves via SQLAlchemy ``before_cursor_execute`` event counting on PostgreSQL
(``digires_test``) that all five optimized hotspots run in constant query /
round-trip counts as ``N`` grows, and that ``endpoints/schedules.py`` obeys the
repository/service layering rule.
"""

from __future__ import annotations

import ast
import fnmatch
from collections.abc import AsyncIterator, Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.config_parameter import ConfigParameter
from app.models.enums import (
    AssetType,
    BuildingType,
    Country,
    EnvironmentType,
    ExperimentStatus,
    ProfileKind,
    ScenarioStrategy,
)
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.lec import LEC
from app.models.scenario import Scenario
from app.models.user import User
from app.services import scenario_endpoint_service
from app.services.cache_service import _DELETE_BATCH_SIZE, CacheService
from app.services.config_service import ConfigService
from app.services.troef.lec_runner import _profile_from_database
from tests.conftest import test_engine


@contextmanager
def count_sql_queries() -> Generator[list[str], None, None]:
    """Record every SQL statement executed on ``test_engine`` inside the block."""
    statements: list[str] = []

    def _before_cursor_execute(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    sync_engine = test_engine.sync_engine
    event.listen(sync_engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield statements
    finally:
        event.remove(sync_engine, "before_cursor_execute", _before_cursor_execute)


@contextmanager
def count_commits(session: AsyncSession) -> Generator[list[str], None, None]:
    """Record every commit issued on *session* inside the block."""
    commits: list[str] = []

    def _after_commit(sync_session: Any) -> None:
        commits.append("commit")

    sync_session = session.sync_session
    event.listen(sync_session, "after_commit", _after_commit)
    try:
        yield commits
    finally:
        event.remove(sync_session, "after_commit", _after_commit)


def _sample_kpis(revenue: float) -> dict[str, float]:
    return {
        "annual_revenue_eur": revenue,
        "self_consumption_rate": 0.65,
        "peak_reduction_pct": 18.5,
        "co2_reduction_kg": 420.0,
        "risk_score": 0.12,
    }


async def _create_user(db: AsyncSession, email: str) -> User:
    user = User(
        email=email,
        password_hash="hashed-test-password",
        name="Query Test User",
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


# ---------------------------------------------------------------------------
# 1. Schedules layering AST check + O(1) GET /api/v1/schedules query count
# ---------------------------------------------------------------------------


def test_schedules_endpoint_has_no_sqlalchemy_imports_or_direct_db_calls() -> None:
    """endpoints/schedules.py must delegate all persistence to schedule_service."""
    schedules_path = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "api"
        / "v1"
        / "endpoints"
        / "schedules.py"
    )
    source = schedules_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(schedules_path))

    sqlalchemy_imports: list[str] = []
    direct_db_calls: list[str] = []
    forbidden_db_methods = {"execute", "add", "add_all", "commit", "refresh", "delete"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sqlalchemy" or alias.name.startswith("sqlalchemy."):
                    sqlalchemy_imports.append(f"L{node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "sqlalchemy" or mod.startswith("sqlalchemy."):
                sqlalchemy_imports.append(f"L{node.lineno}: from {mod} import ...")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if (
                isinstance(node.func.value, ast.Name)
                and node.func.value.id == "db"
                and node.func.attr in forbidden_db_methods
            ):
                direct_db_calls.append(f"L{node.lineno}: db.{node.func.attr}(...)")

    assert not sqlalchemy_imports, (
        "endpoints/schedules.py imported sqlalchemy directly:\n"
        + "\n".join(sqlalchemy_imports)
    )
    assert not direct_db_calls, (
        "endpoints/schedules.py performed direct db.* persistence calls:\n"
        + "\n".join(direct_db_calls)
    )


async def test_list_schedules_executes_constant_sql_queries_as_n_grows(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    """GET /api/v1/schedules must run in O(1) queries for 2 vs 8 schedules."""

    async def _seed_schedule_with_runs(
        index: int, *, runs_count: int
    ) -> tuple[int, list[int]]:
        resp = await auth_client.post(
            "/api/v1/schedules",
            json={
                "name": f"Daily Forecast {index}",
                "template_config": {"engine_id": "innova", "service": "forecasting"},
                "interval_seconds": 3600,
            },
        )
        assert resp.status_code == 201, resp.text
        schedule_id = int(resp.json()["id"])
        owner_id = int(resp.json()["owner_id"])

        base_ts = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        created_exp_ids: list[int] = []
        for run_idx in range(runs_count):
            exp = Experiment(
                created_by=owner_id,
                name=f"Auto Run {index}-{run_idx}",
                engine_id="innova",
                service="forecasting",
                status=ExperimentStatus.COMPLETED,
                source_schedule_id=schedule_id,
                created_at=base_ts + timedelta(minutes=run_idx),
                duration_sec=1.5 + run_idx,
                results={"metrics": {"mae": round(0.1 * (run_idx + 1), 3)}},
                logs=[],
            )
            db.add(exp)
            await db.flush()
            created_exp_ids.append(exp.id)
        await db.commit()
        return schedule_id, created_exp_ids

    # Seed 2 schedules (first one with 10 runs to also verify limit=8 truncation).
    first_schedule_id, first_exp_ids = await _seed_schedule_with_runs(0, runs_count=10)
    await _seed_schedule_with_runs(1, runs_count=3)

    with count_sql_queries() as queries_n2:
        resp_2 = await auth_client.get("/api/v1/schedules")
    assert resp_2.status_code == 200
    items_2 = resp_2.json()
    assert len(items_2) == 2

    first_item = next(item for item in items_2 if item["id"] == first_schedule_id)
    assert len(first_item["recent_runs"]) == 8
    # Newest runs first: last 8 created IDs in reverse order.
    assert [r["id"] for r in first_item["recent_runs"]] == list(
        reversed(first_exp_ids[-8:])
    )

    # Grow to 8 schedules with 3 runs each.
    for idx in range(2, 8):
        await _seed_schedule_with_runs(idx, runs_count=3)

    with count_sql_queries() as queries_n8:
        resp_8 = await auth_client.get("/api/v1/schedules")
    assert resp_8.status_code == 200
    items_8 = resp_8.json()
    assert len(items_8) == 8
    assert all(len(item["recent_runs"]) >= 3 for item in items_8)

    # Auth user lookup + schedules SELECT + single window-function recent_runs SELECT.
    assert len(queries_n2) == len(queries_n8), (
        f"Expected O(1) queries for GET /api/v1/schedules: "
        f"N=2 ran {len(queries_n2)}, N=8 ran {len(queries_n8)}"
    )
    assert len(queries_n8) <= 4

    # Verify GET /{id}, PATCH /{id}, DELETE /{id}, 404, and 422 via service layer.
    get_resp = await auth_client.get(f"/api/v1/schedules/{first_schedule_id}")
    assert get_resp.status_code == 200
    assert len(get_resp.json()["recent_runs"]) == 8

    patch_resp = await auth_client.patch(
        f"/api/v1/schedules/{first_schedule_id}",
        json={"name": "Renamed Daily Forecast", "enabled": False},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["name"] == "Renamed Daily Forecast"
    assert patch_resp.json()["enabled"] is False

    bad_create = await auth_client.post(
        "/api/v1/schedules",
        json={"name": "No Timing", "template_config": {}},
    )
    assert bad_create.status_code == 422

    missing_resp = await auth_client.get("/api/v1/schedules/999999")
    assert missing_resp.status_code == 404

    del_resp = await auth_client.delete(f"/api/v1/schedules/{first_schedule_id}")
    assert del_resp.status_code == 204
    after_del = await auth_client.get(f"/api/v1/schedules/{first_schedule_id}")
    assert after_del.status_code == 404


# ---------------------------------------------------------------------------
# 2. LEC runner _profile_from_database O(1) query count (2 vs 8 buildings)
# ---------------------------------------------------------------------------


async def test_lec_profile_from_database_executes_constant_sql_queries(
    db: AsyncSession,
) -> None:
    """_profile_from_database must execute constant queries for 2 vs 8 buildings."""
    user = await _create_user(db, "lec-n1-test@example.com")
    env = Environment(
        name="LEC Query Count Env",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
        latitude=52.1,
        longitude=5.1,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    async def _seed_lec(num_buildings: int) -> tuple[LEC, list[int]]:
        lec = LEC(
            name=f"LEC-{num_buildings}",
            transformer_capacity_kw=500.0,
            topologies={},
            environment_id=env.id,
        )
        db.add(lec)
        await db.flush()

        building_ids: list[int] = []
        for idx in range(num_buildings):
            b = Building(
                name=f"Building {num_buildings}-{idx}",
                building_type=BuildingType.OFFICE,
                floor_area_m2=250.0,
                environment_id=env.id,
                lec_id=lec.id,
            )
            db.add(b)
            await db.flush()
            building_ids.append(b.id)

            # Seed DEMAND timeseries for every building; omit PV on half so the
            # conditional bulk asset query executes for both N=2 and N=8.
            db.add(
                BuildingTimeSeries(
                    building_id=b.id,
                    kind=ProfileKind.DEMAND,
                    year=2024,
                    values=[float(idx + 1)] * 8760,
                    cadence_minutes=60,
                    unit="kW",
                    row_count=8760,
                )
            )
            if idx % 2 == 0:
                db.add(
                    BuildingTimeSeries(
                        building_id=b.id,
                        kind=ProfileKind.PV,
                        year=2024,
                        values=[0.5 * (idx + 1)] * 8760,
                        cadence_minutes=60,
                        unit="kW",
                        row_count=8760,
                    )
                )
            else:
                db.add(
                    Asset(
                        name=f"Rooftop PV {idx}",
                        asset_type=AssetType.SOLAR_PV,
                        capacity_kw=10.0,
                        environment_id=env.id,
                        building_id=b.id,
                    )
                )
        await db.commit()
        return lec, building_ids

    lec_2, b_ids_2 = await _seed_lec(2)
    lec_8, b_ids_8 = await _seed_lec(8)

    with count_sql_queries() as queries_n2:
        profile_2, _ = await _profile_from_database(
            db, environment_id=env.id, lec_id=lec_2.id, year=2024
        )
    with count_sql_queries() as queries_n8:
        profile_8, sources_8 = await _profile_from_database(
            db, environment_id=env.id, lec_id=lec_8.id, year=2024
        )

    assert profile_2.building_ids == b_ids_2
    assert profile_8.building_ids == b_ids_8
    assert len(profile_8.demand_by_bus) == 8
    assert len(profile_8.pv_by_bus) == 8
    assert [source["pv"] for source in sources_8] == ["stored", "estimated"] * 4
    # Exact 6 queries: env + lec building IDs + bulk buildings + bulk timeseries
    # + stored years (half of the PV is missing) + bulk assets.
    assert len(queries_n2) == len(queries_n8) == 6, (
        f"Expected constant 6 SQL queries: N=2 ran {len(queries_n2)}, "
        f"N=8 ran {len(queries_n8)}"
    )


# ---------------------------------------------------------------------------
# 3. scenario_endpoint_service.compare_scenarios O(1) query count (2 vs 6)
# ---------------------------------------------------------------------------


async def test_compare_scenarios_executes_constant_sql_queries_and_preserves_order(
    db: AsyncSession,
) -> None:
    """compare_scenarios must run in O(1) queries and preserve order + error semantics."""
    user = await _create_user(db, "scenario-n1-test@example.com")
    env = Environment(
        name="Scenario Env",
        environment_type=EnvironmentType.BUILDING,
        country=Country.NL,
        user_id=user.id,
    )
    other_env = Environment(
        name="Other Env",
        environment_type=EnvironmentType.BUILDING,
        country=Country.NL,
        user_id=user.id,
    )
    db.add_all([env, other_env])
    await db.flush()

    scenarios: list[Scenario] = []
    for idx in range(6):
        s = Scenario(
            name=f"Scenario {idx}",
            strategy=ScenarioStrategy.BALANCED,
            parameters={"horizon_hours": 24},
            results=_sample_kpis(1000.0 + idx * 100.0),
            environment_id=env.id,
        )
        db.add(s)
        scenarios.append(s)

    foreign_scenario = Scenario(
        name="Foreign Scenario",
        strategy=ScenarioStrategy.BALANCED,
        parameters={"horizon_hours": 24},
        results=_sample_kpis(500.0),
        environment_id=other_env.id,
    )
    db.add(foreign_scenario)
    await db.commit()

    ids_2 = f"{scenarios[1].id},{scenarios[0].id}"
    ids_6 = ",".join(str(s.id) for s in reversed(scenarios))

    with count_sql_queries() as queries_n2:
        res_2 = await scenario_endpoint_service.compare_scenarios(
            db, environment_id=env.id, user_id=user.id, ids=ids_2
        )
    with count_sql_queries() as queries_n6:
        res_6 = await scenario_endpoint_service.compare_scenarios(
            db, environment_id=env.id, user_id=user.id, ids=ids_6
        )

    assert [s.id for s in res_2.scenarios] == [scenarios[1].id, scenarios[0].id]
    assert [s.id for s in res_6.scenarios] == [s.id for s in reversed(scenarios)]
    # Exact 2 queries: environment ownership check + bulk get_scenarios_by_ids.
    assert len(queries_n2) == len(queries_n6) == 2, (
        f"Expected constant 2 SQL queries: N=2 ran {len(queries_n2)}, "
        f"N=6 ran {len(queries_n6)}"
    )

    # Preserve 403 for cross-environment scenario and 404 for unknown scenario.
    with pytest.raises(scenario_endpoint_service.ScenarioForbiddenError):
        await scenario_endpoint_service.compare_scenarios(
            db,
            environment_id=env.id,
            user_id=user.id,
            ids=f"{scenarios[0].id},{foreign_scenario.id}",
        )
    with pytest.raises(scenario_endpoint_service.ScenarioNotFoundError):
        await scenario_endpoint_service.compare_scenarios(
            db,
            environment_id=env.id,
            user_id=user.id,
            ids=f"{scenarios[0].id},999999",
        )


# ---------------------------------------------------------------------------
# 4. ConfigService.set_many O(1) query count + 1 commit + NULL global guard
# ---------------------------------------------------------------------------


async def test_config_set_many_environment_and_global_scopes_o1_and_no_duplicates(
    db: AsyncSession,
) -> None:
    """set_many must run in O(1) SQL queries, 1 commit, and never duplicate global rows."""
    params_2 = {f"test.key_{i}": i for i in range(2)}
    params_10 = {f"test.key_{i}": i * 10 for i in range(10)}

    # --- Environment scope (non-NULL scope_id): 1 bulk INSERT ON CONFLICT + 1 commit ---
    with count_sql_queries() as env_q2, count_commits(db) as env_c2:
        await ConfigService.set_many(
            db, scope="environment", scope_id=101, parameters=params_2
        )
    with count_sql_queries() as env_q10, count_commits(db) as env_c10:
        await ConfigService.set_many(
            db, scope="environment", scope_id=102, parameters=params_10
        )
    # Re-upsert existing environment keys
    updated_env_10 = {k: v + 1 for k, v in params_10.items()}
    with count_sql_queries() as env_upsert_q, count_commits(db) as env_upsert_c:
        await ConfigService.set_many(
            db, scope="environment", scope_id=102, parameters=updated_env_10
        )

    assert len(env_q2) == len(env_q10) == len(env_upsert_q) == 1
    assert len(env_c2) == len(env_c10) == len(env_upsert_c) == 1
    assert (
        await ConfigService.get_scope_map(db, scope="environment", scope_id=102)
        == updated_env_10
    )

    # --- Global scope (NULL scope_id): 1 SELECT + batched insert/update + 1 commit ---
    global_2 = {f"global.a_{i}": i for i in range(2)}
    global_10 = {f"global.b_{i}": i * 10 for i in range(10)}

    with count_sql_queries() as glob_q2, count_commits(db) as glob_c2:
        await ConfigService.set_many(
            db, scope="global", scope_id=None, parameters=global_2
        )
    with count_sql_queries() as glob_q10, count_commits(db) as glob_c10:
        await ConfigService.set_many(
            db, scope="global", scope_id=None, parameters=global_10
        )

    assert len(glob_q2) == len(glob_q10), (
        f"Expected O(1) SQL statements for global insert: "
        f"K=2 ran {len(glob_q2)}, K=10 ran {len(glob_q10)}"
    )
    assert len(glob_c2) == len(glob_c10) == 1

    # Re-upsert all 10 global keys — must update in place with 0 duplicate rows!
    global_10_updated = {k: v + 5 for k, v in global_10.items()}
    with count_sql_queries() as glob_u10, count_commits(db) as glob_uc10:
        await ConfigService.set_many(
            db, scope="global", scope_id=None, parameters=global_10_updated
        )

    assert len(glob_u10) == len(glob_q10), (
        f"Expected O(1) SQL statements for global update: "
        f"insert ran {len(glob_q10)}, update ran {len(glob_u10)}"
    )
    assert len(glob_uc10) == 1

    row_count_result = await db.execute(
        select(func.count(ConfigParameter.id)).where(
            ConfigParameter.scope == "global",
            ConfigParameter.scope_id.is_(None),
            ConfigParameter.key.in_(list(global_10.keys())),
        )
    )
    assert int(row_count_result.scalar_one()) == 10
    stored_global = await ConfigService.get_scope_map(db, scope="global", scope_id=None)
    for k, expected in global_10_updated.items():
        assert stored_global[k] == expected


# ---------------------------------------------------------------------------
# 5. CacheService chunked delete (450 keys -> 3 calls of sizes 200, 200, 50)
# ---------------------------------------------------------------------------


class _RecordingAsyncRedis:
    """In-memory AsyncRedisClient recording batch sizes passed to ``delete``."""

    def __init__(self, keys: list[str]) -> None:
        self.store: dict[str, str] = {k: "1" for k in keys}
        self.delete_batch_sizes: list[int] = []

    async def get(self, name: str) -> str | bytes | None:
        return self.store.get(name)

    async def setex(self, name: str, time: int, value: str) -> object:
        self.store[name] = value
        return True

    async def scan_iter(self, match: str | None = None) -> AsyncIterator[str | bytes]:
        for key in list(self.store.keys()):
            if match is None or fnmatch.fnmatchcase(key, match):
                yield key

    async def delete(self, *names: str | bytes) -> int:
        self.delete_batch_sizes.append(len(names))
        removed = 0
        for name in names:
            key = name.decode("utf-8") if isinstance(name, bytes) else name
            if key in self.store:
                del self.store[key]
                removed += 1
        return removed

    async def ping(self) -> object:
        return True


async def test_cache_invalidation_batches_deletes_into_200_key_chunks() -> None:
    """450 matching keys must trigger exactly 3 delete(*chunk) calls: 200, 200, 50."""
    assert _DELETE_BATCH_SIZE == 200

    # invalidate_prefix
    prefix_keys = [f"shap:hash_{i:04d}" for i in range(450)]
    unrelated_keys = ["other:keep_me"]
    fake_prefix_redis = _RecordingAsyncRedis(prefix_keys + unrelated_keys)
    svc = CacheService()
    svc.redis = fake_prefix_redis

    deleted = await svc.invalidate_prefix("shap:")
    assert deleted == 450
    assert fake_prefix_redis.delete_batch_sizes == [200, 200, 50]
    assert list(fake_prefix_redis.store.keys()) == unrelated_keys

    # invalidate_simulation_cache
    sim_keys = [f"counterfactual:42:param_{i:04d}" for i in range(450)]
    other_sim_keys = ["counterfactual:99:keep"]
    fake_sim_redis = _RecordingAsyncRedis(sim_keys + other_sim_keys)
    svc.redis = fake_sim_redis

    await svc.invalidate_simulation_cache(42)
    assert fake_sim_redis.delete_batch_sizes == [200, 200, 50]
    assert list(fake_sim_redis.store.keys()) == other_sim_keys
