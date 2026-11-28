"""
Demand profile generation service.

Pure functions — NO database dependency. Takes a Building ORM instance,
returns plain dicts suitable for storing in DemandProfile rows.
"""

from app.models.building import Building


def generate_demand_profiles(building: Building) -> list[dict]:  # type: ignore[type-arg]
    """
    Generate simplified 24-hour demand profiles for a building.

    Returns a list of dicts each containing:
        demand_type (str), resolution (str), values (list[float] 24 items in kW),
        peak_kw (float), annual_kwh (float)
    """
    profiles: list[dict] = []  # type: ignore[type-arg]

    floor_area = building.floor_area_m2
    # Handle both enum and plain string for building_type
    btype: str = (
        building.building_type.value
        if hasattr(building.building_type, "value")
        else str(building.building_type)
    )
    year: int = building.construction_year or 2000

    # ---------------------------------------------------------------
    # Space heating
    # ---------------------------------------------------------------
    heating_kwh_m2 = building.heating_demand_kwh_m2_yr
    if heating_kwh_m2 is None:
        # Estimate from construction year
        if year < 1975:
            heating_kwh_m2 = 180.0
        elif year < 1990:
            heating_kwh_m2 = 120.0
        elif year < 2010:
            heating_kwh_m2 = 80.0
        else:
            heating_kwh_m2 = 40.0

        # Building type modifier
        type_mod = {
            "OFFICE": 1.2,
            "SCHOOL": 0.9,
            "HOTEL": 1.1,
            "RETAIL": 0.8,
        }.get(btype, 1.0)
        heating_kwh_m2 *= type_mod

    annual_kwh_heating = heating_kwh_m2 * floor_area
    peak_kw_heating = annual_kwh_heating / 2000.0

    # 24-hour shape (indices 0-5 = 00:00-05:59 → near zero)
    heating_shape = [
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.3,
        0.8,
        1.0,
        0.9,
        0.7,
        0.6,
        0.6,
        0.7,
        0.8,
        0.9,
        1.0,
        0.8,
        0.6,
        0.5,
        0.6,
        0.8,
        1.0,
        0.9,
    ]
    shape_max = max(heating_shape)
    heating_values = [s / shape_max * peak_kw_heating for s in heating_shape]

    profiles.append(
        {
            "demand_type": "SPACE_HEATING",
            "resolution": "hourly",
            "values": heating_values,
            "peak_kw": peak_kw_heating,
            "annual_kwh": annual_kwh_heating,
        }
    )

    # ---------------------------------------------------------------
    # Electricity
    # ---------------------------------------------------------------
    elec_kwh_m2 = building.electricity_demand_kwh_m2_yr
    if elec_kwh_m2 is None:
        elec_kwh_m2 = {
            "OFFICE": 50.0,
            "SCHOOL": 20.0,
            "HOTEL": 60.0,
            "RETAIL": 40.0,
            "WAREHOUSE": 15.0,
        }.get(btype, 30.0)

    annual_kwh_elec = elec_kwh_m2 * floor_area
    # Diversity factor of 3: peak ≈ 3× average hourly load
    peak_kw_elec = annual_kwh_elec / 8760.0 * 3.0

    if btype in ("OFFICE", "SCHOOL"):
        elec_shape = [
            0.1,
            0.1,
            0.1,
            0.1,
            0.1,
            0.15,
            0.3,
            0.6,
            0.9,
            1.0,
            1.0,
            0.9,
            0.7,
            0.9,
            1.0,
            1.0,
            0.9,
            0.7,
            0.4,
            0.2,
            0.15,
            0.1,
            0.1,
            0.1,
        ]
    else:
        # Residential and other building types: evening peak
        elec_shape = [
            0.2,
            0.2,
            0.15,
            0.15,
            0.2,
            0.3,
            0.5,
            0.6,
            0.5,
            0.45,
            0.4,
            0.4,
            0.5,
            0.45,
            0.4,
            0.5,
            0.7,
            0.9,
            1.0,
            0.95,
            0.85,
            0.7,
            0.5,
            0.3,
        ]

    elec_max = max(elec_shape)
    elec_values = [s / elec_max * peak_kw_elec for s in elec_shape]

    profiles.append(
        {
            "demand_type": "ELECTRICITY",
            "resolution": "hourly",
            "values": elec_values,
            "peak_kw": peak_kw_elec,
            "annual_kwh": annual_kwh_elec,
        }
    )

    return profiles
