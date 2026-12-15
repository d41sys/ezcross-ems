"""Pydantic v2 request and response schemas for P2X hydrogen endpoints."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas._validators import FiniteFloat, NonNegativeFiniteFloat

MIN_HORIZON_STEPS = 4
MAX_HORIZON_STEPS = 720

P2X_STRICT_REQUEST_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)


class HydratedEnvironmentInfo(BaseModel):
    """Site provenance metadata when an evaluation hydrates defaults from an environment."""

    environment_id: int
    environment_name: str
    country: str
    solar_pv_capacity_kw: float
    applied_defaults: list[str]


# ---------------------------------------------------------------------------
# 1. Green Hydrogen Value Chain (EU RFNBO + LCOH + Unconstrained Grid Baseline)
# ---------------------------------------------------------------------------


class HydrogenValueChainRequest(BaseModel):
    """Input payload for end-to-end electrolyser, storage, RFNBO, and LCOH analysis."""

    model_config = P2X_STRICT_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, ge=1)

    # Electrolyser dispatch parameters
    available_power_kw: list[NonNegativeFiniteFloat] = Field(
        ...,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    rated_capacity_kw: float = Field(default=2_000.0, gt=0.0, le=1_000_000.0)
    technology: Literal["PEM", "ALKALINE", "SOEC"] = "PEM"
    timestep_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    waste_heat_recovery_fraction: float = Field(default=0.5, ge=0.0, le=1.0)

    # Pressurized storage chain parameters
    h2_demand_kg: list[NonNegativeFiniteFloat] | None = Field(
        default=None,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    storage_capacity_kg: float = Field(default=1_000.0, gt=0.0, le=10_000_000.0)
    initial_storage_kg: float = Field(default=200.0, ge=0.0)
    storage_pressure_bar: float = Field(default=350.0, ge=1.0, le=1_000.0)

    # EU RFNBO (2023/1184 & 2023/1185) parameters
    temporal_correlation: Literal["hourly", "monthly"] = "hourly"
    additionality_met: bool = True
    geographical_correlation_met: bool = True
    grid_ef_kg_co2e_per_kwh: float | None = Field(default=None, ge=0.0, le=5.0)
    renewable_avail_kwh: list[NonNegativeFiniteFloat] | None = Field(
        default=None,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )

    # Economics & baseline parameters
    electricity_price_eur_per_kwh: float = Field(default=0.055, ge=0.0, le=10.0)
    baseline_grid_price_eur_per_kwh: float | None = Field(default=None, ge=0.0, le=10.0)
    project_lifetime_years: int = Field(default=20, ge=1, le=60)
    discount_rate: float = Field(default=0.07, ge=0.0, le=0.5)
    heat_credit_eur_per_kwh: float = Field(default=0.03, ge=0.0, le=5.0)
    o2_credit_eur_per_kg: float = Field(default=0.0, ge=0.0, le=5.0)
    annualize: bool = True

    @model_validator(mode="after")
    def _validate_series_and_bounds(self) -> HydrogenValueChainRequest:
        n_steps = len(self.available_power_kw)
        if max(self.available_power_kw) <= 0.0:
            raise ValueError(
                "available_power_kw must contain at least one strictly positive value"
            )
        if self.h2_demand_kg is not None and len(self.h2_demand_kg) != n_steps:
            raise ValueError(
                f"h2_demand_kg length ({len(self.h2_demand_kg)}) must match "
                f"available_power_kw length ({n_steps})"
            )
        if (
            self.renewable_avail_kwh is not None
            and len(self.renewable_avail_kwh) != n_steps
        ):
            raise ValueError(
                f"renewable_avail_kwh length ({len(self.renewable_avail_kwh)}) must "
                f"match available_power_kw length ({n_steps})"
            )
        if self.initial_storage_kg > self.storage_capacity_kg:
            raise ValueError("initial_storage_kg cannot exceed storage_capacity_kg")
        return self


class HydrogenValueChainBaselineDelta(BaseModel):
    """Comparison of the evaluated scenario against unconstrained grid electrolysis."""

    baseline_label: str
    baseline_electricity_price_eur_per_kwh: float
    baseline_net_lcoh_eur_per_kg: float
    baseline_ghg_intensity_kg_co2e_per_kg_h2: float
    baseline_rfnbo_share: float
    baseline_rfnbo_compliant: bool
    lcoh_delta_eur_per_kg: float
    ghg_intensity_delta_kg_co2e_per_kg_h2: float
    rfnbo_share_delta: float


class HydrogenValueChainResponse(BaseModel):
    """Response payload for green hydrogen value chain analysis."""

    electrolyser: dict[str, Any]
    storage: dict[str, Any]
    rfnbo: dict[str, Any]
    lcoh: dict[str, Any]
    annualization_factor: float
    all_reconciled: bool
    summary: dict[str, Any]
    baseline_delta: HydrogenValueChainBaselineDelta
    hydrated_from_environment: HydratedEnvironmentInfo | None = None


# ---------------------------------------------------------------------------
# 2. ISO 6976 Power-to-Gas Blending, Sabatier & Linepack Storage
# ---------------------------------------------------------------------------


class PowerToGasBlendingRequest(BaseModel):
    """Input payload for ISO 6976 H2 gas blending, Sabatier methanation, and linepack."""

    model_config = P2X_STRICT_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, ge=1)

    elec_price_eur_per_kwh: list[FiniteFloat] = Field(
        ...,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    gas_demand_kw_th: list[NonNegativeFiniteFloat] = Field(
        ...,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    gas_price_eur_per_kwh_th: float | list[NonNegativeFiniteFloat] = Field(
        default=0.048
    )
    curtailed_res_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)

    grid_spec: Literal["H_gas", "L_gas", "custom"] | None = None
    base_composition: dict[str, NonNegativeFiniteFloat] | None = None
    h2_max_vol_fraction: float = Field(default=0.20, gt=0.0, le=1.0)

    # Positive defaults override the 0.0 calculation-engine defaults
    p_elec_max_kw: float = Field(default=1_500.0, gt=0.0, le=1_000_000.0)
    eta_elec_lhv: float = Field(default=0.68, gt=0.0, le=1.0)
    p_sabatier_h2_max_kw: float = Field(default=800.0, ge=0.0, le=1_000_000.0)
    eta_heat_recovery: float = Field(default=0.75, ge=0.0, le=1.0)
    co2_price_eur_per_t: float = Field(default=60.0, ge=0.0, le=2_000.0)
    heat_credit_eur_per_kwh_th: float = Field(default=0.035, ge=0.0, le=5.0)
    pipe_geometric_volume_m3: float = Field(default=120.0, ge=0.0, le=1_000_000.0)
    enforce_terminal_linepack: bool = True

    @model_validator(mode="after")
    def _validate_series_and_spec(self) -> PowerToGasBlendingRequest:
        n_steps = len(self.elec_price_eur_per_kwh)
        if len(self.gas_demand_kw_th) != n_steps:
            raise ValueError(
                f"gas_demand_kw_th length ({len(self.gas_demand_kw_th)}) must match "
                f"elec_price_eur_per_kwh length ({n_steps})"
            )
        if isinstance(self.gas_price_eur_per_kwh_th, list):
            if len(self.gas_price_eur_per_kwh_th) != n_steps:
                raise ValueError(
                    f"gas_price_eur_per_kwh_th length "
                    f"({len(self.gas_price_eur_per_kwh_th)}) must match "
                    f"elec_price_eur_per_kwh length ({n_steps})"
                )
        else:
            if (
                not math.isfinite(self.gas_price_eur_per_kwh_th)
                or self.gas_price_eur_per_kwh_th < 0.0
            ):
                raise ValueError("gas_price_eur_per_kwh_th must be a finite float >= 0")

        if self.curtailed_res_kw is not None and len(self.curtailed_res_kw) != n_steps:
            raise ValueError(
                f"curtailed_res_kw length ({len(self.curtailed_res_kw)}) must match "
                f"elec_price_eur_per_kwh length ({n_steps})"
            )
        if self.grid_spec == "custom" and self.base_composition is None:
            raise ValueError("base_composition is required when grid_spec='custom'")
        return self


class PowerToGasBlendingResponse(BaseModel):
    """Response payload for ISO 6976 power-to-gas blending and linepack dispatch."""

    metadata: dict[str, Any]
    kpis: dict[str, Any]
    timeseries: dict[str, Any]
    hydrated_from_environment: HydratedEnvironmentInfo | None = None


# ---------------------------------------------------------------------------
# 3. SAE J2601 Hydrogen Refueling Station (Cascade + AFIR Art. 6 + RFNBO)
# ---------------------------------------------------------------------------


class HydrogenRefuelingStationRequest(BaseModel):
    """Input payload for SAE J2601 H35/H70 refueling station optimization."""

    model_config = P2X_STRICT_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, ge=1)

    h35_demand_kg: list[NonNegativeFiniteFloat] = Field(
        ...,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    h70_demand_kg: list[NonNegativeFiniteFloat] = Field(
        ...,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    electricity_price_eur_per_kwh: list[FiniteFloat] = Field(
        ...,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    pv_generation_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None,
        min_length=MIN_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    ambient_temp_c: float = Field(default=15.0, ge=-60.0, le=65.0)
    electrolyser_max_power_kw: float = Field(default=3_000.0, gt=0.0, le=1_000_000.0)
    grid_import_cap_kw: float | None = Field(default=None, ge=0.0, le=1_000_000.0)
    grid_emission_factor_kg_co2e_per_kwh: float | None = Field(
        default=None, ge=0.0, le=5.0
    )
    storage_terminal_min_kg: float | None = Field(default=None, ge=0.0)
    total_capex_eur: float = Field(default=6_500_000.0, ge=0.0)
    discount_rate: float = Field(default=0.06, ge=0.0, le=0.5)
    lifetime_years: float = Field(default=15.0, ge=1.0, le=60.0)
    h70_dispenser_capacity_kg_per_h: float = Field(default=120.0, ge=0.0)
    h35_dispenser_capacity_kg_per_h: float = Field(default=120.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_series_alignment(self) -> HydrogenRefuelingStationRequest:
        n_steps = len(self.h35_demand_kg)
        if len(self.h70_demand_kg) != n_steps:
            raise ValueError(
                f"h70_demand_kg length ({len(self.h70_demand_kg)}) must match "
                f"h35_demand_kg length ({n_steps})"
            )
        if len(self.electricity_price_eur_per_kwh) != n_steps:
            raise ValueError(
                f"electricity_price_eur_per_kwh length "
                f"({len(self.electricity_price_eur_per_kwh)}) must match "
                f"h35_demand_kg length ({n_steps})"
            )
        if self.pv_generation_kw is not None and len(self.pv_generation_kw) != n_steps:
            raise ValueError(
                f"pv_generation_kw length ({len(self.pv_generation_kw)}) must match "
                f"h35_demand_kg length ({n_steps})"
            )
        total_demand = math.fsum(self.h35_demand_kg) + math.fsum(self.h70_demand_kg)
        if total_demand <= 0.0:
            raise ValueError(
                "At least one positive refueling demand value is required across "
                "h35_demand_kg and h70_demand_kg"
            )
        return self


class HydrogenRefuelingStationResponse(BaseModel):
    """Response payload for SAE J2601 refueling station evaluation."""

    thermodynamics: dict[str, Any]
    dispatch: dict[str, Any]
    cascade: dict[str, Any]
    economics: dict[str, Any]
    baseline_grid_only: dict[str, Any]
    baseline_delta: dict[str, Any]
    compliance: dict[str, Any]
    hydrated_from_environment: HydratedEnvironmentInfo | None = None
