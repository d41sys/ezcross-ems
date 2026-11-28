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

from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field

from ezcross_engine.district import District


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
        Optimisation horizon length in hours (must match the districts).
    timestep_minutes:
        Resolution of each time step (default 60 = hourly).
    """

    model_config = ConfigDict(frozen=True)

    name: str = Field(default="network")
    districts: tuple[District, ...] = Field(min_length=1)

    substation_limit_kw: float | None = Field(
        default=None,
        description="Substation capacity (kW). None = unconstrained.",
    )
    horizon_hours: int = Field(default=24, gt=0)
    timestep_minutes: int = Field(default=60, gt=0)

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
        return tuple(sum(row) for row in zip(*loads))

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
        actions: dict[str, dict[str, float]],
        *,
        hour: int,
        soc_state: dict[str, dict[str, float]],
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
        new_soc: dict[str, dict[str, float]] = {}
        per_district: dict[str, dict[str, object]] = {}

        substation_net_kw = 0.0
        total_unmet_kw = 0.0
        total_curtailed_kw = 0.0

        for district in self.districts:
            district_actions = actions.get(district.name, {})
            district_soc = soc_state.get(district.name, {})
            result = district.step(
                district_actions,
                hour=hour,
                soc_state=district_soc,
            )
            new_soc[district.name] = dict(result.info["soc_state"])  # type: ignore[arg-type]
            substation_net_kw += result.net_import_kw
            total_unmet_kw += float(result.info["unmet_kw"])  # type: ignore[arg-type]
            total_curtailed_kw += float(result.info["curtailed_kw"])  # type: ignore[arg-type]
            per_district[district.name] = {
                "net_import_kw": result.net_import_kw,
                "reward": result.reward,
            }

        import_kw = max(0.0, substation_net_kw)
        export_kw = max(0.0, -substation_net_kw)

        substation_excess_kw = 0.0
        if self.substation_limit_kw is not None:
            substation_excess_kw = max(
                0.0, max(import_kw, export_kw) - self.substation_limit_kw
            )

        # Default reward = sum of district rewards (already cost-based).
        reward = sum(
            float(info["reward"]) for info in per_district.values()  # type: ignore[arg-type]
        )

        terminated = hour >= self.horizon_hours - 1
        return NetworkStepResult(
            net_import_kw=substation_net_kw,
            reward=reward,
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
