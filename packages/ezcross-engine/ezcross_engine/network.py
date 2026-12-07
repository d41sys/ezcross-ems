"""
Network — top-level container for a multi-LEC distribution network.

The third optimisation tier above :class:`~ezcross_engine.district.District`:
a Network owns several Districts (LECs) connected under a shared HV/MV
substation. Where a District coordinates buildings under one MV/LV transformer,
a Network coordinates districts under one substation feeder — enforcing the
substation capacity and aggregating district net loads for grid-level dispatch
(OPF / hierarchical RL).

Mirrors the :class:`District` design: immutable Pydantic model, derived
aggregate properties, pure ``step()``/``reset()`` for RL, and ``summary()``.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Mapping
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ezcross_engine.district import District


def _require_finite_float(
    value: object,
    *,
    name: str,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(
            f"{name} must be a real number (not bool), got {type(value).__name__}"
        )
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and out <= 0.0:
        raise ValueError(f"{name} must be > 0, got {out!r}")
    if min_value is not None and out < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {out!r}")
    return out


def _extract_soc_state(
    info: Mapping[str, object], *, district_name: str
) -> dict[str, float]:
    raw_soc = info.get("soc_state")
    if not isinstance(raw_soc, Mapping):
        raise TypeError(
            f"District {district_name!r} step info['soc_state'] must be a mapping, "
            f"got {type(raw_soc).__name__}"
        )
    soc: dict[str, float] = {}
    for key, val in raw_soc.items():
        if not isinstance(key, str):
            raise TypeError(
                f"soc_state keys for district {district_name!r} must be str, "
                f"got {type(key).__name__}"
            )
        soc[key] = _require_finite_float(
            val, name=f"soc_state[{district_name!r}][{key!r}]", min_value=0.0
        )
    return soc


def _sanitize_nested_mapping(
    mapping: Mapping[str, Mapping[str, float]],
    *,
    valid_districts: set[str],
    arg_name: str,
    min_value: float | None = None,
) -> dict[str, dict[str, float]]:
    if not isinstance(mapping, Mapping):
        raise TypeError(f"{arg_name} must be a mapping, got {type(mapping).__name__}")
    sanitized: dict[str, dict[str, float]] = {}
    for district_name, inner in mapping.items():
        if not isinstance(district_name, str) or district_name not in valid_districts:
            raise ValueError(f"Unknown district {district_name!r} in {arg_name}")
        if not isinstance(inner, Mapping):
            raise TypeError(
                f"{arg_name}[{district_name!r}] must be a mapping, "
                f"got {type(inner).__name__}"
            )
        district_values: dict[str, float] = {}
        for building_name, value in inner.items():
            if not isinstance(building_name, str):
                raise TypeError(
                    f"Building key in {arg_name}[{district_name!r}] must be str, "
                    f"got {type(building_name).__name__}"
                )
            district_values[building_name] = _require_finite_float(
                value,
                name=f"{arg_name}[{district_name!r}][{building_name!r}]",
                min_value=min_value,
            )
        sanitized[district_name] = district_values
    return sanitized


# ── Step result (gymnasium-like) ─────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class NetworkStepResult:
    """Result of a single :meth:`Network.step` call.

    Attributes
    ----------
    net_import_kw:
        Aggregate power drawn from the upstream grid at the substation this
        time step (kW). Negative = export to the upstream grid.
    reward:
        Scalar reward signal (default: negative substation import cost).
    info:
        Per-district breakdown, substation excess, and debug metadata.
    terminated:
        True when the episode (horizon) has ended.
    """

    net_import_kw: float
    reward: float
    info: dict[str, object] = field(default_factory=dict)
    terminated: bool = False

    def __post_init__(self) -> None:
        _require_finite_float(
            self.net_import_kw, name="NetworkStepResult.net_import_kw"
        )
        _require_finite_float(self.reward, name="NetworkStepResult.reward")
        if not isinstance(self.terminated, bool):
            raise TypeError(
                f"NetworkStepResult.terminated must be a bool, "
                f"got {type(self.terminated).__name__}"
            )


# ── Network ────────────────────────────────────────────────────────────────────


class Network(BaseModel):
    """A multi-LEC distribution network under a shared substation.

    Parameters
    ----------
    name:
        Human-readable label (e.g. feeder or substation ID).
    districts:
        Districts (LECs) connected under the substation.
    substation_limit_kw:
        HV/MV substation capacity (kW). ``None`` = unconstrained.
    horizon_hours:
        Optimisation horizon length in hours.
    timestep_minutes:
        Resolution of each time step (default 60 = hourly).
    """

    model_config = ConfigDict(frozen=True)

    name: str = Field(default="network")
    districts: tuple[District, ...] = Field(min_length=1)

    substation_limit_kw: float | None = Field(
        default=None,
        gt=0.0,
        allow_inf_nan=False,
        description="Substation capacity (kW). None = unconstrained.",
    )
    horizon_hours: int = Field(default=24, gt=0)
    timestep_minutes: int = Field(default=60, gt=0)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Network.name must be a non-empty string")
        return value

    @field_validator("horizon_hours", "timestep_minutes", mode="before")
    @classmethod
    def _reject_bool_ints(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("Integer bound must not be a bool")
        return value

    @field_validator("substation_limit_kw", mode="before")
    @classmethod
    def _validate_substation_limit(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("substation_limit_kw must not be a bool")
        if isinstance(value, (int, float)) and not math.isfinite(float(value)):
            raise ValueError("substation_limit_kw must be finite")
        return value

    @model_validator(mode="after")
    def _validate_districts(self) -> Network:
        seen: set[str] = set()
        for idx, district in enumerate(self.districts):
            if not district.name.strip():
                raise ValueError(f"districts[{idx}].name must be a non-empty string")
            if district.name in seen:
                raise ValueError(
                    f"Network contains duplicate district name {district.name!r}"
                )
            seen.add(district.name)
            if (
                isinstance(district.horizon_hours, bool)
                or not isinstance(district.horizon_hours, int)
                or district.horizon_hours <= 0
            ):
                raise ValueError(
                    f"districts[{district.name!r}].horizon_hours must be a positive "
                    f"int, got {district.horizon_hours!r}"
                )
            if (
                isinstance(district.timestep_minutes, bool)
                or not isinstance(district.timestep_minutes, int)
                or district.timestep_minutes <= 0
            ):
                raise ValueError(
                    f"districts[{district.name!r}].timestep_minutes must be a "
                    f"positive int, got {district.timestep_minutes!r}"
                )
            _require_finite_float(
                district.grid_limit_kw,
                name=f"districts[{district.name!r}].grid_limit_kw",
                strictly_positive=True,
            )
            if district.transformer_limit_kw is not None:
                _require_finite_float(
                    district.transformer_limit_kw,
                    name=f"districts[{district.name!r}].transformer_limit_kw",
                    strictly_positive=True,
                )
            for b in district.buildings:
                for val in b.energy_profile.values:
                    _require_finite_float(
                        val,
                        name=f"districts[{district.name!r}].{b.name!r}.energy_profile",
                    )
                if b.pv_generation is not None:
                    for val in b.pv_generation.values:
                        _require_finite_float(
                            val,
                            name=(
                                f"districts[{district.name!r}].{b.name!r}.pv_generation"
                            ),
                        )
        return self

    # ── Derived properties ────────────────────────────────────────────────────

    @property
    def n_districts(self) -> int:
        return len(self.districts)

    @property
    def total_buildings(self) -> int:
        return sum(d.n_buildings for d in self.districts)

    @property
    def total_pv_kw(self) -> float:
        return sum(d.total_pv_kw for d in self.districts)

    @property
    def total_storage_kwh(self) -> float:
        return sum(d.total_storage_kwh for d in self.districts)

    @property
    def net_load(self) -> tuple[float, ...]:
        """Aggregate net electrical load across all districts (kWh/h).

        Computed as the hour-wise sum of each district's ``net_load``.
        """
        if not self.districts:
            return tuple(0.0 for _ in range(self.horizon_hours))
        loads = [d.net_load for d in self.districts]
        return tuple(sum(row) for row in zip(*loads, strict=True))

    @property
    def peak_net_load_kw(self) -> float:
        return max(self.net_load, default=0.0)

    # ── Gymnasium-compatible interface ────────────────────────────────────────

    def reset(self) -> dict[str, dict[str, float]]:
        """Return the initial per-district SoC state for a new episode.

        The Network is immutable, so episode state is returned rather than
        stored. The result maps ``district_name → {building_name → SoC kWh}``
        by delegating to each District's :meth:`District.reset`.
        """
        return {d.name: d.reset() for d in self.districts}

    def step(
        self,
        actions: Mapping[str, Mapping[str, float]],
        *,
        hour: int,
        soc_state: Mapping[str, Mapping[str, float]],
    ) -> NetworkStepResult:
        """Advance one time step (pure) and return the aggregate step result.

        Delegates per-district physics to :meth:`District.step` and aggregates
        the district net flows at the substation. Does not mutate ``self`` or
        the input ``soc_state``; the updated SoC is returned in
        ``NetworkStepResult.info["soc_state"]``.

        Parameters
        ----------
        actions:
            Nested mapping ``district_name → {building_name → BESS setpoint kW}``.
            Districts/buildings absent from the mapping idle.
        hour:
            Current hour index (0-based).
        soc_state:
            Current nested per-district SoC, from :meth:`reset` or a prior step.
        """
        if isinstance(hour, bool) or not isinstance(hour, numbers.Integral):
            raise TypeError(
                f"hour must be an int (not bool), got {type(hour).__name__}"
            )
        hour_int = int(hour)
        if hour_int < 0 or hour_int >= self.horizon_hours:
            raise ValueError(
                f"hour out of range [0, {self.horizon_hours - 1}]: {hour_int}"
            )

        valid_districts = {d.name for d in self.districts}
        clean_actions = _sanitize_nested_mapping(
            actions,
            valid_districts=valid_districts,
            arg_name="actions",
        )
        clean_soc_state = _sanitize_nested_mapping(
            soc_state,
            valid_districts=valid_districts,
            arg_name="soc_state",
            min_value=0.0,
        )

        new_soc: dict[str, dict[str, float]] = {}
        per_district: dict[str, dict[str, float]] = {}

        substation_net_kw = 0.0
        total_unmet_kw = 0.0
        total_curtailed_kw = 0.0
        total_reward = 0.0

        for district in self.districts:
            district_actions = clean_actions.get(district.name, {})
            district_soc = clean_soc_state.get(district.name, {})
            result = district.step(
                district_actions,
                hour=hour_int,
                soc_state=district_soc,
            )
            district_net_kw = _require_finite_float(
                result.net_import_kw,
                name=f"districts[{district.name!r}].net_import_kw",
            )
            district_reward = _require_finite_float(
                result.reward,
                name=f"districts[{district.name!r}].reward",
            )
            unmet_kw = _require_finite_float(
                result.info.get("unmet_kw"),
                name=f"districts[{district.name!r}].unmet_kw",
                min_value=0.0,
            )
            curtailed_kw = _require_finite_float(
                result.info.get("curtailed_kw"),
                name=f"districts[{district.name!r}].curtailed_kw",
                min_value=0.0,
            )

            new_soc[district.name] = _extract_soc_state(
                result.info, district_name=district.name
            )
            substation_net_kw += district_net_kw
            total_unmet_kw += unmet_kw
            total_curtailed_kw += curtailed_kw
            total_reward += district_reward
            per_district[district.name] = {
                "net_import_kw": district_net_kw,
                "reward": district_reward,
            }

        substation_net_kw = _require_finite_float(
            substation_net_kw, name="substation_net_kw"
        )
        total_reward = _require_finite_float(total_reward, name="reward")
        import_kw = max(0.0, substation_net_kw)
        export_kw = max(0.0, -substation_net_kw)

        substation_excess_kw = 0.0
        if self.substation_limit_kw is not None:
            substation_excess_kw = max(
                0.0, max(import_kw, export_kw) - self.substation_limit_kw
            )

        terminated = hour_int >= self.horizon_hours - 1
        return NetworkStepResult(
            net_import_kw=substation_net_kw,
            reward=total_reward,
            info={
                "soc_state": new_soc,
                "import_kw": import_kw,
                "export_kw": export_kw,
                "unmet_kw": total_unmet_kw,
                "curtailed_kw": total_curtailed_kw,
                "substation_excess_kw": substation_excess_kw,
                "districts": per_district,
            },
            terminated=terminated,
        )

    # ── Metadata ─────────────────────────────────────────────────────────────

    def summary(self) -> dict[str, object]:
        return {
            "name": self.name,
            "n_districts": self.n_districts,
            "total_buildings": self.total_buildings,
            "horizon_hours": self.horizon_hours,
            "timestep_minutes": self.timestep_minutes,
            "substation_limit_kw": self.substation_limit_kw,
            "total_pv_kw": self.total_pv_kw,
            "total_storage_kwh": self.total_storage_kwh,
            "peak_net_load_kw": self.peak_net_load_kw,
            "districts": [d.summary() for d in self.districts],
        }
