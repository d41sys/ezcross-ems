from app.tasks.celery_app import celery_app


@celery_app.task(bind=True, name="demand.generate_profiles")  # type: ignore[untyped-decorator]
def generate_demand_profiles_task(
    self: object, environment_id: int, country: str
) -> dict[str, object]:
    """Generate 8,760h demand profiles for an environment asynchronously."""
    self.update_state(state="PROGRESS", meta={"percent": 0, "status": "Starting..."})  # type: ignore[attr-defined]

    from app.services.calculations.demand_electricity import (
        generate_electricity_profile,
    )
    from app.services.calculations.demand_heating import generate_heating_profile
    from app.services.calculations.outdoor_temperature import (
        generate_temperature_profile,
    )

    temps = generate_temperature_profile(country)
    self.update_state(  # type: ignore[attr-defined]
        state="PROGRESS", meta={"percent": 20, "status": "Temperature profile done"}
    )

    # Heating profile (residential default for now)
    heating = generate_heating_profile(temps, "RESIDENTIAL", 1000.0)
    self.update_state(  # type: ignore[attr-defined]
        state="PROGRESS", meta={"percent": 60, "status": "Demand profiles done"}
    )

    electricity = generate_electricity_profile("RESIDENTIAL", 1000.0)
    self.update_state(  # type: ignore[attr-defined]
        state="PROGRESS", meta={"percent": 90, "status": "Electricity done"}
    )

    return {
        "environment_id": environment_id,
        "profiles_count": 2,
        "status": "complete",
        "profiles": {
            "heating": {
                "demand_type": "SPACE_HEATING",
                "resolution": "hourly",
                "values": heating,
                "peak_kw": max(heating) if heating else 0.0,
                "annual_kwh": sum(heating),
            },
            "electricity": {
                "demand_type": "ELECTRICITY",
                "resolution": "hourly",
                "values": electricity,
                "peak_kw": max(electricity) if electricity else 0.0,
                "annual_kwh": sum(electricity),
            },
        },
    }
