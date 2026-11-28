"""Space cooling demand profile."""

# Cooling load coefficient per building type (W/m²K above comfort threshold)
COOLING_COEFF: dict[str, float] = {
    "RESIDENTIAL": 0.8,
    "OFFICE": 1.5,
    "SCHOOL": 1.2,
    "RETAIL": 2.0,
    "HOTEL": 1.3,
    "WAREHOUSE": 0.5,
    "PRODUCTION": 1.8,
    "MIXED": 1.2,
}

T_COOLING_THRESHOLD = 24.0  # °C — cooling activates above this


def generate_cooling_profile(
    temps: list[float],
    building_type: str,
    floor_area_m2: float,
    t_threshold: float = T_COOLING_THRESHOLD,
) -> list[float]:
    """Generate 8,760h space cooling demand profile (kWh/h).

    Cooling activates when outdoor temperature exceeds threshold.

    Args:
        temps: 8,760 outdoor temperatures (°C)
        building_type: BuildingType enum value as string
        floor_area_m2: Total floor area in m²
        t_threshold: Temperature above which cooling activates (default 24°C)

    Returns:
        List of 8,760 hourly cooling demand values in kWh.
    """
    coeff = COOLING_COEFF.get(building_type, 1.2)

    profile: list[float] = []
    for t_out in temps:
        delta_t = max(0.0, t_out - t_threshold)
        q_kw = coeff * floor_area_m2 * delta_t / 1000.0
        profile.append(round(q_kw, 3))

    return profile
