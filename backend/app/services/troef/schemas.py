"""Pydantic schemas for TROEF building runtime inputs."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

_MIN_SIM_YEAR = 1900
_MAX_SIM_YEAR = 2200


def _reject_bool_and_non_finite_float(value: Any, field_name: str) -> Any:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a number, not bool")
    if isinstance(value, (int, float)) and not math.isfinite(float(value)):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return value


def _reject_bool_int(value: Any, field_name: str) -> Any:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer, not bool")
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(f"{field_name} must be a finite integer, got {value!r}")
    return value


def _validate_safe_csv_path(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be empty")
    if "\x00" in stripped:
        raise ValueError(f"{field_name} must not contain null bytes")
    if ".." in Path(stripped).parts:
        raise ValueError(
            f"{field_name} must not contain parent-directory traversal ('..')"
        )
    return stripped


class TroefBuildingRuntimeInput(BaseModel):
    """Runtime input bundle passed to the TROEF building solver.

    Fields mirror the TROEF building script's command-line arguments.
    Efficiency values are normalised to fractions (0..1), not percentages.
    Fields not yet consumed by the solver are preserved in hidden_fields.
    """

    environment_id: int = Field(ge=1)
    simulation_row_id: str

    # TROEF building model parameters
    sim_year: int = Field(ge=_MIN_SIM_YEAR, le=_MAX_SIM_YEAR)
    pv_factor: float = Field(ge=0.0)
    bat_factor: float = Field(ge=0.0)
    bat_cycle: int = Field(ge=0)
    soc_max: float = Field(ge=0.0, le=100.0)
    soc_min: float = Field(ge=0.0, le=100.0)
    soc_last: float = Field(ge=0.0, le=100.0)
    sim_power_use: float = Field(ge=0.0)
    sim_power_contract: float = Field(ge=0.0)
    bat_cap: float = Field(ge=0.0)
    bat_lim_rate: float = Field(ge=0.0)
    bat_ch_eff: float = Field(gt=0.0, le=1.0)
    bat_disch_eff: float = Field(gt=0.0, le=1.0)

    # CSV file paths (uploaded or default)
    demand_csv_path: str
    pv_csv_path: str
    price_csv_path: str

    # Dormant TROEF fields preserved for future use
    hidden_fields: dict[str, Any] = Field(default_factory=dict)

    @field_validator("environment_id", "sim_year", "bat_cycle", mode="before")
    @classmethod
    def _validate_int_fields(cls, value: Any, info: Any) -> Any:
        return _reject_bool_int(value, info.field_name)

    @field_validator(
        "pv_factor",
        "bat_factor",
        "soc_max",
        "soc_min",
        "soc_last",
        "sim_power_use",
        "sim_power_contract",
        "bat_cap",
        "bat_lim_rate",
        "bat_ch_eff",
        "bat_disch_eff",
        mode="before",
    )
    @classmethod
    def _validate_float_fields(cls, value: Any, info: Any) -> Any:
        return _reject_bool_and_non_finite_float(value, info.field_name)

    @field_validator(
        "pv_factor",
        "bat_factor",
        "soc_max",
        "soc_min",
        "soc_last",
        "sim_power_use",
        "sim_power_contract",
        "bat_cap",
        "bat_lim_rate",
        "bat_ch_eff",
        "bat_disch_eff",
    )
    @classmethod
    def _ensure_finite_float(cls, value: float, info: Any) -> float:
        if not math.isfinite(value):
            raise ValueError(f"{info.field_name} must be finite, got {value!r}")
        return value

    @field_validator("demand_csv_path", "pv_csv_path", "price_csv_path", mode="before")
    @classmethod
    def _validate_csv_paths(cls, value: Any, info: Any) -> str:
        return _validate_safe_csv_path(value, info.field_name)

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> TroefBuildingRuntimeInput:
        if self.soc_min > self.soc_max:
            raise ValueError(
                f"soc_min ({self.soc_min}) must not exceed soc_max ({self.soc_max})"
            )
        return self
