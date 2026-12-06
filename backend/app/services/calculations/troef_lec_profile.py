"""Build TROEF-style LEC annual profile inputs.

Pure helpers only: no DB, no filesystem access. Repository/service layers adapt
stored time-series and generated fallback profiles into these contracts.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Sequence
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
        return _sum_columns(self.demand_by_bus, name="demand_by_bus")

    @property
    def total_pv(self) -> list[float]:
        return _sum_columns(self.pv_by_bus, name="pv_by_bus")


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _coerce_finite_float(
    value: object,
    name: str,
    *,
    allow_negative: bool = True,
) -> float:
    if (
        isinstance(value, bool)
        or type(value).__name__ == "bool_"
        or not isinstance(value, numbers.Real)
    ):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite real number") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if not allow_negative and numeric < 0.0:
        raise ValueError(f"{name} must be non-negative, got {numeric!r}")
    return _clean_zero(numeric)


def _coerce_int(value: object, name: str) -> int:
    if (
        isinstance(value, bool)
        or type(value).__name__ == "bool_"
        or not isinstance(value, numbers.Integral)
    ):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return int(value)


def _require_sequence(values: object, name: str) -> Sequence[object]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a sequence")
    return values


def _normalise(
    values: Sequence[float],
    horizon_hours: int,
    *,
    name: str,
    allow_negative: bool = False,
) -> list[float]:
    seq = _require_sequence(values, name)
    validated = [
        _coerce_finite_float(item, f"{name}[{idx}]", allow_negative=allow_negative)
        for idx, item in enumerate(seq)
    ]
    normalised = validated[:horizon_hours]
    if len(normalised) < horizon_hours:
        normalised.extend([0.0] * (horizon_hours - len(normalised)))
    return normalised


def _sum_columns(
    rows: Sequence[Sequence[float]],
    *,
    name: str = "rows",
) -> list[float]:
    seq_rows = _require_sequence(rows, name)
    if not seq_rows:
        return []

    validated_rows: list[list[float]] = []
    expected_horizon: int | None = None
    for row_idx, raw_row in enumerate(seq_rows):
        row_seq = _require_sequence(raw_row, f"{name}[{row_idx}]")
        if expected_horizon is None:
            expected_horizon = len(row_seq)
        elif len(row_seq) != expected_horizon:
            raise ValueError(
                f"{name}[{row_idx}] length {len(row_seq)} does not match "
                f"expected horizon {expected_horizon}"
            )
        validated_rows.append(
            [
                _coerce_finite_float(item, f"{name}[{row_idx}][{col_idx}]")
                for col_idx, item in enumerate(row_seq)
            ]
        )

    assert expected_horizon is not None
    totals: list[float] = []
    for hour in range(expected_horizon):
        try:
            col_sum = math.fsum(row[hour] for row in validated_rows)
        except OverflowError as exc:
            raise ValueError(f"{name} column sum at index {hour} overflowed") from exc
        if not math.isfinite(col_sum):
            raise ValueError(f"{name} column sum at index {hour} overflowed")
        totals.append(_clean_zero(col_sum))
    return totals


def _series_or_default(
    values: Sequence[float] | None,
    *,
    horizon_hours: int,
    default: float,
    name: str,
    allow_negative: bool,
) -> list[float]:
    if values is None:
        return [default] * horizon_hours
    return _normalise(
        values,
        horizon_hours,
        name=name,
        allow_negative=allow_negative,
    )


def build_lec_profile(
    buildings: Sequence[LECBuildingProfileInput],
    *,
    horizon_hours: int | None = None,
    prices_eur_kwh: Sequence[float] | None = None,
    co2_factor_kg_kwh: Sequence[float] | None = None,
    default_price_eur_kwh: float = 0.22,
    default_co2_factor_kg_kwh: float = 0.389,
) -> LECProfile:
    """Aggregate building profiles into the LEC input shape used by the solver."""
    building_seq = _require_sequence(buildings, "buildings")
    if not building_seq:
        raise ValueError("At least one building profile is required")

    validated_buildings: list[LECBuildingProfileInput] = []
    for idx, building in enumerate(building_seq):
        if not isinstance(building, LECBuildingProfileInput):
            raise ValueError(
                f"buildings[{idx}] must be an LECBuildingProfileInput instance"
            )
        _coerce_int(building.building_id, f"buildings[{idx}].building_id")
        if not isinstance(building.building_name, str):
            raise ValueError(f"buildings[{idx}].building_name must be a string")
        _require_sequence(building.demand_kw, f"buildings[{idx}].demand_kw")
        _require_sequence(building.pv_kw, f"buildings[{idx}].pv_kw")
        validated_buildings.append(building)

    default_price = _coerce_finite_float(
        default_price_eur_kwh, "default_price_eur_kwh", allow_negative=True
    )
    default_co2 = _coerce_finite_float(
        default_co2_factor_kg_kwh,
        "default_co2_factor_kg_kwh",
        allow_negative=False,
    )

    if horizon_hours is not None:
        resolved_horizon = _coerce_int(horizon_hours, "horizon_hours")
        if resolved_horizon <= 0:
            raise ValueError("horizon_hours must be positive")
    else:
        resolved_horizon = max(
            max(len(building.demand_kw), len(building.pv_kw))
            for building in validated_buildings
        )
        if resolved_horizon <= 0:
            raise ValueError("horizon_hours must be positive")

    return LECProfile(
        building_ids=[int(building.building_id) for building in validated_buildings],
        building_names=[building.building_name for building in validated_buildings],
        demand_by_bus=[
            _normalise(
                building.demand_kw,
                resolved_horizon,
                name=f"buildings[{idx}].demand_kw",
                allow_negative=False,
            )
            for idx, building in enumerate(validated_buildings)
        ],
        pv_by_bus=[
            _normalise(
                building.pv_kw,
                resolved_horizon,
                name=f"buildings[{idx}].pv_kw",
                allow_negative=False,
            )
            for idx, building in enumerate(validated_buildings)
        ],
        prices_eur_kwh=_series_or_default(
            prices_eur_kwh,
            horizon_hours=resolved_horizon,
            default=default_price,
            name="prices_eur_kwh",
            allow_negative=True,
        ),
        co2_factor_kg_kwh=_series_or_default(
            co2_factor_kg_kwh,
            horizon_hours=resolved_horizon,
            default=default_co2,
            name="co2_factor_kg_kwh",
            allow_negative=False,
        ),
        delta_t_hours=[1.0] * resolved_horizon,
    )
