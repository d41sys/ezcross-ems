"""Copy the rows of one environment inside the caller's transaction."""

from __future__ import annotations

from collections.abc import Mapping
from itertools import batched
from typing import NamedTuple

from sqlalchemy import case, insert, inspect, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.database import Base
from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.config_parameter import ConfigParameter
from app.models.enums import EnvironmentStatus
from app.models.environment import Environment
from app.models.lec import LEC
from app.repositories.environment import get_environment

# An id is three of the 32,767 values that one statement may have.
_IDS_AT_ONCE = 5000
_OWN_COLUMNS = frozenset({"id", "created_at", "updated_at"})
_SERIALIZATION_FAILURE = "40001"


class CopiedEnvironment(NamedTuple):
    """The new environment, and where each row of the original went."""

    environment: Environment
    buildings: dict[int, int]
    lecs: dict[int, int]


def _clone[Row: Base](row: Row, **changes: object) -> Row:
    """Build an unsaved row with the columns of ``row``.

    Empty columns are left out: a JSON column that is given None stores a JSON null.
    """
    model = type(row)
    columns = {
        column.key: getattr(row, column.key)
        for column in inspect(model).column_attrs
        if column.key not in _OWN_COLUMNS
    }
    columns.update(changes)
    return model(**{key: item for key, item in columns.items() if item is not None})


async def _copy_rows[Row: (Building, LEC, Asset)](
    db: AsyncSession,
    model: type[Row],
    source_id: int,
    copy_id: int,
    links: Mapping[str, Mapping[int, int]],
) -> dict[int, int]:
    """Copy the rows of ``model``; ``links`` renumbers the columns that name a row."""
    result = await db.execute(
        select(model).where(model.environment_id == source_id).order_by(model.id)
    )
    rows = list(result.scalars())
    copies = [
        _clone(
            row,
            environment_id=copy_id,
            **{column: ids.get(getattr(row, column)) for column, ids in links.items()},
        )
        for row in rows
    ]
    db.add_all(copies)
    await db.flush()
    return {row.id: copy.id for row, copy in zip(rows, copies, strict=True)}


async def _copy_owned[Row: (BuildingTimeSeries, ConfigParameter)](
    db: AsyncSession,
    model: type[Row],
    owner: InstrumentedAttribute[int] | InstrumentedAttribute[int | None],
    ids: Mapping[int, int],
    *,
    scope: str | None = None,
) -> None:
    """Copy rows inside the database: a year of hourly values never leaves it."""
    names: list[str] = [
        name
        for name in inspect(model).column_attrs.keys()
        if name not in _OWN_COLUMNS and name != owner.key
    ]
    columns = [getattr(model, name) for name in names]
    for some in batched(ids.items(), _IDS_AT_ONCE):
        new = dict(some)
        rows = select(case(new, value=owner), *columns).where(owner.in_(new))
        if scope is not None:
            rows = rows.where(ConfigParameter.scope == scope)
        await db.execute(insert(model).from_select([owner.key, *names], rows))


async def lock_at_one_moment(
    db: AsyncSession, environment_id: int, *, user_id: int
) -> Environment | None:
    """Lock an environment in a transaction that sees every table at the same moment.

    Otherwise an edit during a copy would be only in the tables that are read after it.
    What ``db`` did before is committed: a transaction keeps the isolation it began with.
    """
    await db.commit()
    while True:
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        try:
            return await get_environment(
                db, environment_id, user_id=user_id, for_update=True
            )
        except DBAPIError as error:
            # It changed while this waited for the lock: look at it as it is now.
            if getattr(error.orig, "sqlstate", None) != _SERIALIZATION_FAILURE:
                raise
            await db.rollback()


async def copy_environment(
    db: AsyncSession, source: Environment, *, name: str
) -> CopiedEnvironment:
    """Copy an environment with its site, profiles and parameters; do not commit.

    Runs, experiments, scenarios, alert rules and schedules stay with the original. The
    metadata still has to be renumbered, so the copy has none yet.
    """
    environment = _clone(
        source,
        name=name,
        status=EnvironmentStatus.DRAFT,
        metadata_=None,
        # Like a new one: a workspace counts every environment in it.
        workspace_id=None,
    )
    db.add(environment)
    await db.flush()

    lecs = await _copy_rows(db, LEC, source.id, environment.id, {})
    buildings = await _copy_rows(
        db, Building, source.id, environment.id, {"lec_id": lecs}
    )
    assets = await _copy_rows(
        db, Asset, source.id, environment.id, {"building_id": buildings}
    )

    await _copy_owned(db, BuildingTimeSeries, BuildingTimeSeries.building_id, buildings)
    for scope, ids in (
        ("environment", {source.id: environment.id}),
        ("lec", lecs),
        ("building", buildings),
        ("asset", assets),
    ):
        await _copy_owned(
            db, ConfigParameter, ConfigParameter.scope_id, ids, scope=scope
        )
    return CopiedEnvironment(environment, buildings, lecs)
