"""Pydantic schemas for TROEF building runtime inputs."""

from typing import Any

from pydantic import BaseModel


class TroefBuildingRuntimeInput(BaseModel):
    """Runtime input bundle passed to the TROEF building solver.

    Fields mirror the TROEF building script's command-line arguments.
    Efficiency values are normalised to fractions (0..1), not percentages.
    Fields not yet consumed by the solver are preserved in hidden_fields.
    """

    environment_id: int
    simulation_row_id: str

    # TROEF building model parameters
    sim_year: int
    pv_factor: float
    bat_factor: float
    bat_cycle: int
    soc_max: float
    soc_min: float
    soc_last: float
    sim_power_use: float
    sim_power_contract: float
    bat_cap: float
    bat_lim_rate: float
    bat_ch_eff: float
    bat_disch_eff: float

    # CSV file paths (uploaded or default)
    demand_csv_path: str
    pv_csv_path: str
    price_csv_path: str

    # Dormant TROEF fields preserved for future use
    hidden_fields: dict[str, Any]
