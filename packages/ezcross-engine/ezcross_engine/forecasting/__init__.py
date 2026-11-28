"""
Forecasting utilities — PV generation, demand, and temperature profiles.

PV forecasting requires the ``[pvlib]`` optional extra.
Demand forecasting with LightGBM requires the ``[lgbm]`` optional extra.
"""

from ezcross_engine.forecasting.demand import forecast_demand
from ezcross_engine.forecasting.forecasters import (
    ForecastContext,
    Forecaster,
    ForecastResult,
    build_forecaster,
)
from ezcross_engine.forecasting.lstm_demo import generate_lstm_demo_forecast
from ezcross_engine.forecasting.temperature import generate_temperature
from ezcross_engine.forecasting.tide_demo import generate_tide_demo_forecast
from ezcross_engine.forecasting.workflow import run_forecasting_workflow

__all__ = [
    "ForecastContext",
    "ForecastResult",
    "Forecaster",
    "build_forecaster",
    "forecast_demand",
    "generate_lstm_demo_forecast",
    "generate_temperature",
    "generate_tide_demo_forecast",
    "run_forecasting_workflow",
]
