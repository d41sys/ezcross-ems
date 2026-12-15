"""Pydantic v2 schemas for Network-Aware LinDistFlow ADMM and TSO-DSO P-Q FOR."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _StrictInputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# ---------------------------------------------------------------------------
# Shared Radial Feeder Input Schemas
# ---------------------------------------------------------------------------


class RadialBusInput(_StrictInputModel):
    bus_id: str = Field(..., min_length=1, max_length=64)
    is_slack: bool = False


class RadialBranchInput(_StrictInputModel):
    branch_id: str = Field(..., min_length=1, max_length=64)
    from_bus: str = Field(..., min_length=1, max_length=64)
    to_bus: str = Field(..., min_length=1, max_length=64)
    r_ohm: float = Field(..., ge=0.0)
    x_ohm: float = Field(..., ge=0.0)
    s_max_kva: float = Field(..., gt=0.0)


class RadialFeederInput(_StrictInputModel):
    v_nom_kv: float = Field(
        ..., gt=0.0, description="Nominal line-to-line voltage [kV]"
    )
    v_slack_pu: float = Field(default=1.0, gt=0.0)
    v_min_pu: float = Field(default=0.90, gt=0.0)
    v_max_pu: float = Field(default=1.10, gt=0.0)
    pcc_s_max_kva: float | None = Field(
        default=None,
        gt=0.0,
        description=(
            "PCC transformer apparent power rating [kVA]. When omitted and "
            "environment_id is supplied, hydrated from the environment LEC."
        ),
    )
    buses: list[RadialBusInput] = Field(..., min_length=1, max_length=64)
    branches: list[RadialBranchInput] = Field(default_factory=list, max_length=63)


# ---------------------------------------------------------------------------
# Endpoint 1: Network-Aware Privacy-Preserving LinDistFlow ADMM
# ---------------------------------------------------------------------------


class BuildingBessInput(_StrictInputModel):
    capacity_kwh: float = Field(default=0.0, ge=0.0)
    max_charge_kw: float = Field(default=0.0, ge=0.0)
    max_discharge_kw: float = Field(default=0.0, ge=0.0)
    soc_min: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.90, ge=0.0, le=1.0)
    soc_init: float = Field(default=0.50, ge=0.0, le=1.0)
    soc_terminal: float | None = Field(default=None, ge=0.0, le=1.0)
    enforce_terminal_soc: bool = False
    eta_charge: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.95, gt=0.0, le=1.0)
    degradation_eur_per_kwh: float = Field(default=0.0, ge=0.0)


class BuildingAdmmInput(_StrictInputModel):
    building_id: str = Field(..., min_length=1, max_length=64)
    bus_id: str = Field(..., min_length=1, max_length=64)
    demand_kw: list[float] = Field(..., min_length=1, max_length=168)
    pv_kw: list[float] | None = Field(default=None, min_length=1, max_length=168)
    q_base_kvar: list[float] | None = Field(default=None, min_length=1, max_length=168)
    bess: BuildingBessInput | None = None
    inverter_s_max_kva: float | None = Field(default=None, gt=0.0)
    q_min_kvar: float | None = None
    q_max_kvar: float | None = None
    allow_pv_curtailment: bool = False
    pv_curtailment_cost_eur_per_kwh: float = Field(default=0.0, ge=0.0)


class NetworkAdmmOpfRequest(_StrictInputModel):
    environment_id: int | None = Field(default=None, gt=0)
    preset_source: Literal["user_supplied", "sample_preset"] | None = None
    feeder: RadialFeederInput
    buildings: list[BuildingAdmmInput] = Field(..., min_length=1, max_length=32)
    import_price_eur_per_kwh: float | list[float]
    export_price_eur_per_kwh: float | list[float] | None = None
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    max_iter: int = Field(default=300, ge=1, le=2000)
    abs_tol: float = Field(default=1e-4, gt=0.0, le=1e-1)
    rel_tol: float = Field(default=1e-4, gt=0.0, le=1e-1)
    over_relaxation_alpha: float = Field(default=1.6, gt=0.0, lt=2.0)
    initial_rho: float | None = Field(default=None, gt=0.0)


class BuildingExchangeRead(BaseModel):
    bus_id: str
    p_net_kw: list[float]
    q_net_kvar: list[float]


class NetworkAwareDispatchResult(BaseModel):
    total_cost_eur: float
    bus_voltages_pu: dict[str, list[float]]
    v_min_pu: float
    v_max_pu: float
    voltage_violations: int
    max_voltage_excursion_pu: float
    branch_loading_pct: dict[str, list[float]]
    branch_peak_loading_pct: dict[str, float]
    max_branch_loading_pct: float
    thermal_violations: int
    pcc_p_kw: list[float]
    pcc_q_kvar: list[float]
    pcc_loading_pct: list[float]
    max_pcc_loading_pct: float
    pcc_violations: int
    bus_congestion_shadow_price_eur_per_kwh: dict[str, list[float]]
    branch_congestion_shadow_price_eur_per_kvah: dict[str, list[float]]
    max_congestion_shadow_price_eur_per_kwh: float
    all_inverters_feasible: bool
    building_exchanges: dict[str, BuildingExchangeRead]


class CopperPlateBaselineResult(BaseModel):
    total_cost_eur: float
    bus_voltages_pu: dict[str, list[float]]
    v_min_pu: float
    v_max_pu: float
    voltage_violations: int
    max_voltage_excursion_pu: float
    branch_loading_pct: dict[str, list[float]]
    branch_peak_loading_pct: dict[str, float]
    max_branch_loading_pct: float
    thermal_violations: int
    pcc_p_kw: list[float]
    pcc_q_kvar: list[float]
    pcc_loading_pct: list[float]
    max_pcc_loading_pct: float
    pcc_violations: int


class CentralizedOpfReferenceResult(BaseModel):
    total_cost_eur: float
    admm_vs_centralized_rel_gap: float
    v_min_pu: float
    v_max_pu: float
    voltage_violations: int
    thermal_violations: int


class AdmmBaselineDelta(BaseModel):
    voltage_violations_eliminated: int
    thermal_violations_eliminated: int
    max_voltage_excursion_reduction_pu: float
    network_feasibility_cost_delta_eur: float


class PrivacyAuditResult(BaseModel):
    shared_fields: list[str]
    private_fields_retained_locally: list[str]
    coordinator_accesses_private_profiles: bool


class NetworkAdmmOpfResponse(BaseModel):
    data_source: Literal[
        "database_environment_with_user_feeder",
        "user_supplied",
        "sample_preset",
    ]
    environment_id: int | None = None
    hydrated_pcc_s_max_kva: float
    hydration_notes: list[str]
    converged: bool
    iterations: int
    final_rho: float
    primal_residual_history: list[float]
    dual_residual_history: list[float]
    rho_history: list[float]
    network_aware: NetworkAwareDispatchResult
    copper_plate_baseline: CopperPlateBaselineResult
    centralized_reference: CentralizedOpfReferenceResult
    baseline_delta: AdmmBaselineDelta
    privacy_audit: PrivacyAuditResult


# ---------------------------------------------------------------------------
# Endpoint 2: TSO-DSO P-Q Feasible Operating Region (FOR)
# ---------------------------------------------------------------------------


class DerCapabilityInput(_StrictInputModel):
    der_id: str = Field(..., min_length=1, max_length=64)
    bus_id: str = Field(..., min_length=1, max_length=64)
    p_min_kw: float
    p_max_kw: float
    q_min_kvar: float | None = None
    q_max_kvar: float | None = None
    s_rated_kva: float = Field(..., gt=0.0)
    p_base_kw: float = 0.0
    q_base_kvar: float = 0.0


class PqFeasibleOperatingRegionRequest(_StrictInputModel):
    environment_id: int | None = Field(default=None, gt=0)
    preset_source: Literal["user_supplied", "sample_preset"] | None = None
    feeder: RadialFeederInput
    ders: list[DerCapabilityInput] = Field(..., min_length=1, max_length=64)
    n_directions: int = Field(default=36, ge=8, le=72)


class PqVertexRead(BaseModel):
    p_kw: float
    q_kvar: float


class BindingBusRead(BaseModel):
    bus_id: str
    binding_directions: int
    min_voltage_pu: float
    max_voltage_pu: float
    bound_hit: Literal["upper", "lower", "both"]


class BindingBranchRead(BaseModel):
    branch_id: str
    binding_directions: int
    max_loading_pct: float


class PqRegionPolygonResult(BaseModel):
    vertices: list[PqVertexRead]
    vertex_count: int
    area_kva2: float
    p_min_kw: float
    p_max_kw: float
    q_min_kvar: float
    q_max_kvar: float
    all_vertices_feasible: bool
    binding_buses: list[BindingBusRead]
    binding_branches: list[BindingBranchRead]


class PqForBaselineDelta(BaseModel):
    copper_plate_area_kva2: float
    network_aware_area_kva2: float
    for_area_shrink_pct: float
    active_import_headroom_delta_kw: float
    active_export_headroom_delta_kw: float
    reactive_inductive_delta_kvar: float
    reactive_capacitive_delta_kvar: float
    binding_buses: list[BindingBusRead]
    binding_branches: list[BindingBranchRead]


class PqFeasibleOperatingRegionResponse(BaseModel):
    data_source: Literal[
        "database_environment_with_user_feeder",
        "user_supplied",
        "sample_preset",
    ]
    environment_id: int | None = None
    hydrated_pcc_s_max_kva: float
    hydration_notes: list[str]
    n_directions: int
    copper_plate_for: PqRegionPolygonResult
    network_aware_for: PqRegionPolygonResult
    baseline_delta: PqForBaselineDelta
