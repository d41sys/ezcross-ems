"""Scenario model: one site, one battery, forecast series and identified constraints.

Every constraint has a stable ``id`` and a content tag, so the agent edits
constraints by reference (``[id#TAG]``) instead of rewriting the scenario.
Hard constraints (physical or contractual, e.g. a zero-export connection) are
locked: the agent can read them but never change or remove them.

Information sets are explicit: :class:`Forecast` is what the agent and advisor
may see at decision time; :class:`Realisation` is only for the scorer.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ConstraintKind = Literal[
    "import_cap_kw",
    "export_cap_kw",
    "soc_min_frac",
    "soc_max_frac",
    "battery_outage",
    "terminal_soc_min_frac",
]

CONSTRAINT_KINDS: tuple[ConstraintKind, ...] = (
    "import_cap_kw",
    "export_cap_kw",
    "soc_min_frac",
    "soc_max_frac",
    "battery_outage",
    "terminal_soc_min_frac",
)


_SOC_KINDS: frozenset[str] = frozenset({"soc_min_frac", "soc_max_frac", "terminal_soc_min_frac"})
_CAP_KINDS: frozenset[str] = frozenset({"import_cap_kw", "export_cap_kw"})


def _check_safe_identifier(value: str, field_name: str) -> str:
    if not value or not value.strip() or value != value.strip():
        raise ValueError(f"{field_name} must be non-empty without surrounding whitespace")
    if "\x00" in value or "/" in value or "\\" in value or ".." in value:
        raise ValueError(f"{field_name} contains unsafe path characters")
    return value


def content_tag(payload: object) -> str:
    """4-hex content fingerprint of a JSON-serialisable payload."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:4].upper()


class Constraint(BaseModel):
    """A time-windowed limit. ``end`` is exclusive; ``None`` means horizon end."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.\-]*$", max_length=64)
    kind: ConstraintKind
    value: float = 0.0
    start: int = Field(default=0, ge=0)
    end: int | None = Field(default=None, ge=1)
    hard: bool = False
    note: str = ""

    @model_validator(mode="after")
    def _validate_constraint(self) -> Constraint:
        if ".." in self.id:
            raise ValueError("constraint id must not contain '..'")
        if not math.isfinite(self.value):
            raise ValueError(f"constraint {self.id}: value must be finite")
        if self.kind in _CAP_KINDS and self.value < 0:
            raise ValueError(f"constraint {self.id}: {self.kind} must be >= 0")
        if self.kind in _SOC_KINDS and not 0.0 <= self.value <= 1.0:
            raise ValueError(f"constraint {self.id}: {self.kind} must be in [0, 1]")
        if self.end is not None and self.end <= self.start:
            raise ValueError(f"constraint {self.id}: end must be greater than start")
        return self

    @property
    def tag(self) -> str:
        return content_tag(self.model_dump(exclude={"note"}))

    def window(self, horizon: int) -> range:
        return range(self.start, horizon if self.end is None else min(self.end, horizon))


class Battery(BaseModel):
    model_config = ConfigDict(frozen=True)

    capacity_kwh: float = Field(gt=0)
    max_charge_kw: float = Field(ge=0)
    max_discharge_kw: float = Field(ge=0)
    charge_efficiency: float = Field(default=0.95, gt=0, le=1)
    discharge_efficiency: float = Field(default=0.95, gt=0, le=1)
    initial_soc_frac: float = Field(default=0.5, ge=0, le=1)

    @model_validator(mode="after")
    def _check_finite(self) -> Battery:
        for name in (
            "capacity_kwh",
            "max_charge_kw",
            "max_discharge_kw",
            "charge_efficiency",
            "discharge_efficiency",
            "initial_soc_frac",
        ):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"battery.{name} must be finite")
        return self


class Series(BaseModel):
    """Per-step site series. Power in kW (step average), prices in EUR/kWh."""

    model_config = ConfigDict(frozen=True)

    demand_kw: tuple[float, ...]
    pv_kw: tuple[float, ...]
    import_price: tuple[float, ...]
    export_price: tuple[float, ...]

    @model_validator(mode="after")
    def _same_length(self) -> Series:
        lengths = {len(self.demand_kw), len(self.pv_kw), len(self.import_price), len(self.export_price)}
        if len(lengths) != 1 or 0 in lengths:
            raise ValueError("all series must be non-empty and equally long")
        for field_name in SERIES_FIELDS:
            values = getattr(self, field_name)
            if not all(math.isfinite(v) for v in values):
                raise ValueError(f"{field_name} must contain only finite values")
        if any(v < 0 for v in self.demand_kw):
            raise ValueError("demand_kw must be non-negative")
        if any(v < 0 for v in self.pv_kw):
            raise ValueError("pv_kw must be non-negative")
        return self

    @property
    def horizon(self) -> int:
        return len(self.demand_kw)


class Forecast(Series):
    """Decision-time information (point forecasts)."""


class Realisation(Series):
    """Realised values. Never passed to the agent, tools or advisor."""


SERIES_FIELDS = ("demand_kw", "pv_kw", "import_price", "export_price")


class Scenario(BaseModel):
    model_config = ConfigDict(frozen=True)

    site_id: str
    start: datetime
    step_minutes: int = Field(default=15, gt=0)
    battery: Battery
    forecast: Forecast
    constraints: tuple[Constraint, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Scenario:
        _check_safe_identifier(self.site_id, "site_id")
        ids = [c.id for c in self.constraints]
        if len(ids) != len(set(ids)):
            raise ValueError("constraint ids must be unique")
        for c in self.constraints:
            if c.start >= self.horizon or (c.end is not None and c.end <= c.start):
                raise ValueError(f"constraint {c.id}: empty or out-of-horizon window")
        return self

    @property
    def horizon(self) -> int:
        return self.forecast.horizon

    @property
    def dt_hours(self) -> float:
        return self.step_minutes / 60.0

    @property
    def tag(self) -> str:
        return content_tag(self.model_dump(mode="json"))

    def constraint(self, constraint_id: str) -> Constraint | None:
        return next((c for c in self.constraints if c.id == constraint_id), None)

    def step_time(self, step: int) -> datetime:
        return self.start + timedelta(minutes=self.step_minutes * step)

    def step_label(self, step: int) -> str:
        return self.step_time(step).strftime("%Y-%m-%d %H:%M")

    def parse_time(self, value: str) -> int:
        """Map ``HH:MM`` (first day; ``24:00`` = next midnight) or ``YYYY-MM-DD HH:MM`` to a step.

        The horizon end (``step == horizon``) is accepted so windows can be closed.
        """
        text = value.strip().replace("T", " ")
        next_day = text.endswith("24:00")
        if next_day:
            text = text[:-5] + "00:00"
        try:
            moment = (
                datetime.combine(self.start.date(), datetime.strptime(text, "%H:%M").time())
                if len(text) <= 5
                else datetime.strptime(text, "%Y-%m-%d %H:%M")
            )
        except ValueError as exc:
            raise ValueError(f"time {value!r}: use HH:MM or YYYY-MM-DD HH:MM") from exc
        if next_day:
            moment += timedelta(days=1)
        if self.start.tzinfo is not None:
            moment = moment.replace(tzinfo=self.start.tzinfo)
        minutes = (moment - self.start).total_seconds() / 60.0
        step, remainder = divmod(minutes, self.step_minutes)
        if remainder or not 0 <= step <= self.horizon:
            raise ValueError(f"time {value!r} is not a step boundary inside the horizon")
        return int(step)
