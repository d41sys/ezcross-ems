"""How many buildings an optimisation run can have."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.building import count_buildings

_MAX_BUILDINGS = 500
# The aggregator solves 365 days one by one and keeps the hours of every building.
_MAX_BUILDINGS_BY_ALGORITHM = {"day_ahead_aggregator": 12}


def max_buildings(algorithm_id: str) -> int:
    """The most buildings that the algorithm finishes a year of in time."""
    return _MAX_BUILDINGS_BY_ALGORITHM.get(algorithm_id, _MAX_BUILDINGS)


def refuse_too_many_buildings(count: int, algorithm_ids: Sequence[str]) -> None:
    """Raise when one of the algorithms can not finish a run of *count* buildings."""
    for algorithm_id in algorithm_ids:
        most = max_buildings(algorithm_id)
        if count > most:
            raise ValueError(
                f"{algorithm_id} takes up to {most} buildings, and this run has "
                f"{count}. Choose fewer buildings."
            )


async def refuse_too_large_run(
    db: AsyncSession,
    *,
    engine_id: str,
    service: str,
    environment_id: int | None,
    optimization_scope: str | None,
    building_ids: Sequence[int] | None,
    lec_id: int | None,
    algorithm_ids: Sequence[str],
) -> None:
    """Raise before a run is made that would be refused when it starts."""
    # A MetaLearn run has the buildings of its own dataset, and a forecast has none.
    if engine_id == "metalearn" or service == "forecasting" or environment_id is None:
        return
    if building_ids:
        count = len(set(building_ids))
    else:
        count = await count_buildings(
            db,
            environment_id,
            lec_id=lec_id if optimization_scope == "lec" else None,
        )
    refuse_too_many_buildings(count, algorithm_ids or ["rule_based"])
