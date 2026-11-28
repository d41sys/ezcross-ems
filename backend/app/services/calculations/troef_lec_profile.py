"""Build TROEF-style LEC annual profile inputs.

Pure helpers only: no DB, no filesystem access. Repository/service layers adapt
stored time-series and generated fallback profiles into these contracts.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LECBuildingProfileInput:
    building_id: int
    building_name: str
    demand_kw: list[float]
    pv_kw: list[float]


@dataclass(frozen=True)
class LECProfile:
    building_ids: list[int]
    building_names: list[str]
    demand_by_bus: list[list[float]]
    pv_by_bus: list[list[float]]
    prices_eur_kwh: list[float]
    co2_factor_kg_kwh: list[float]
    delta_t_hours: list[float]

    @property
    def total_demand(self) -> list[float]:
        return _sum_columns(self.demand_by_bus)

    @property
    def total_pv(self) -> list[float]:
        return _sum_columns(self.pv_by_bus)


def _normalise(values: list[float], horizon_hours: int) -> list[float]:
    normalised = [float(value) for value in values[:horizon_hours]]
    if len(normalised) < horizon_hours:
        normalised.extend([0.0] * (horizon_hours - len(normalised)))
    return normalised


def _sum_columns(rows: list[list[float]]) -> list[float]:
    if not rows:
        return []
    horizon = len(rows[0])
    return [sum(row[hour] for row in rows) for hour in range(horizon)]


def _series_or_default(
    values: list[float] | None,
    *,
    horizon_hours: int,
    default: float,
) -> list[float]:
    if values is None:
        return [default] * horizon_hours
    return _normalise(values, horizon_hours)


def build_lec_profile(
    buildings: list[LECBuildingProfileInput],
    *,
    horizon_hours: int | None = None,
    prices_eur_kwh: list[float] | None = None,
    co2_factor_kg_kwh: list[float] | None = None,
    default_price_eur_kwh: float = 0.22,
    default_co2_factor_kg_kwh: float = 0.389,
) -> LECProfile:
    """Aggregate building profiles into the LEC input shape used by the solver."""
    if not buildings:
        raise ValueError("At least one building profile is required")

    resolved_horizon = horizon_hours or max(
        max(len(building.demand_kw), len(building.pv_kw)) for building in buildings
    )
    if resolved_horizon <= 0:
        raise ValueError("horizon_hours must be positive")

    return LECProfile(
        building_ids=[building.building_id for building in buildings],
        building_names=[building.building_name for building in buildings],
        demand_by_bus=[
            _normalise(building.demand_kw, resolved_horizon) for building in buildings
        ],
        pv_by_bus=[
            _normalise(building.pv_kw, resolved_horizon) for building in buildings
        ],
        prices_eur_kwh=_series_or_default(
            prices_eur_kwh,
            horizon_hours=resolved_horizon,
            default=default_price_eur_kwh,
        ),
        co2_factor_kg_kwh=_series_or_default(
            co2_factor_kg_kwh,
            horizon_hours=resolved_horizon,
            default=default_co2_factor_kg_kwh,
        ),
        delta_t_hours=[1.0] * resolved_horizon,
    )
