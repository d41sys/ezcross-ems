"""
PV generation forecasting.

Requires the ``[pvlib]`` optional extra::

    pip install ezcross-engine[pvlib]

Migrated from: backend/app/services/calculations/forecast_pv.py
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ezcross_engine.data import ForecastBundle
    from ezcross_engine.devices import SolarPV

try:
    import pvlib  # noqa: F401
    _PVLIB_AVAILABLE = True
except ImportError:
    _PVLIB_AVAILABLE = False

# Default country coordinates (lat, lon)
_COUNTRY_COORDS: dict[str, tuple[float, float]] = {
    "NL": (52.1, 5.3),
    "SE": (59.3, 18.1),
    "BE": (50.8, 4.4),
    "DE": (51.2, 10.5),
    "FR": (46.2, 2.2),
    "ES": (40.4, -3.7),
}


def forecast_pv(
    pv_spec: "SolarPV",
    country: str = "NL",
    year: int = 2021,
    source: str = "clearsky",
) -> "ForecastBundle":
    """Forecast hourly PV generation using pvlib.

    Parameters
    ----------
    pv_spec:
        PV system specification (nominal_kw, tilt, azimuth, efficiency).
    country:
        ISO country code for location defaults.
    year:
        Simulation year.
    source:
        ``"clearsky"`` uses the Ineichen clear-sky model.
        ``"pvgis"`` fetches PVGIS-SARAH3 data (requires internet access).

    Returns
    -------
    ForecastBundle
        Bundle with pv_p10, pv_p50, pv_p90 and zeroed demand.

    Raises
    ------
    ImportError
        If pvlib is not installed.

    Notes
    -----
    Full implementation will be migrated from
    ``backend/app/services/calculations/forecast_pv.py``.
    """
    if not _PVLIB_AVAILABLE:
        raise ImportError(
            "forecast_pv() requires pvlib. Install it with: "
            "pip install ezcross-engine[pvlib]"
        )
    raise NotImplementedError(
        "forecast_pv() will be implemented during algorithm migration. "
        "Use RuleBasedDispatch with a pre-computed ForecastBundle for now."
    )
