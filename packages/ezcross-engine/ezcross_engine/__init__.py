"""
ezcross-engine — Energy optimisation engine for multi-carrier flexibility.

Public API (everything accessible from the top-level import):

    from ezcross_engine import (
        run_optimization,   # top-level entrypoint
        District,           # LEC / district container
        Building,           # building with devices
        ForecastBundle,     # forecast inputs
        Solution,           # optimisation result
        __version__,
    )

Algorithms (import from subpackage):

    from ezcross_engine.algorithms import RuleBasedDispatch
    from ezcross_engine.algorithms.milp import MILPDispatch   # pip install ezcross-engine[milp]
    from ezcross_engine.algorithms.mpc  import MPCDispatch    # pip install ezcross-engine[mpc]

Following darts' convention: only the most commonly used symbols are
re-exported at the top level. Devices, data containers, and KPI helpers
are accessed via their submodules.
"""

__version__ = "0.1.0"

from ezcross_engine.building import Building
from ezcross_engine.controllers import BuildingControllerConfig, run_building_controller
from ezcross_engine.data import ForecastBundle
from ezcross_engine.district import District
from ezcross_engine.engine import run_optimization
from ezcross_engine.network import Network
from ezcross_engine.results import KPIs, Solution
from ezcross_engine.scenario import Scenario
from ezcross_engine.timeseries import TimeSeries

__all__ = [
    "__version__",
    "run_optimization",
    "District",
    "Network",
    "Building",
    "ForecastBundle",
    "Scenario",
    "TimeSeries",
    "BuildingControllerConfig",
    "run_building_controller",
    "Solution",
    "KPIs",
]
