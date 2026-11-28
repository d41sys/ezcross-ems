"""Weather covariate providers.

Open-source weather ingestion for forecasting covariates. The Open-Meteo
crawler is the default provider (free, no API key); provider failures are
surfaced instead of replaced with synthetic forecast inputs.
"""

from app.services.weather.open_meteo import (
    OpenMeteoError,
    WeatherSeries,
    fetch_weather_covariates,
)

__all__ = [
    "OpenMeteoError",
    "WeatherSeries",
    "fetch_weather_covariates",
]
