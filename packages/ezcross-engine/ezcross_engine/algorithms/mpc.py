"""
Model Predictive Control (MPC) dispatch algorithm.

Rolling-horizon MPC: solves a MILP over a prediction window, applies only
the first control step, then advances and re-solves with updated forecasts.

Requires the ``[mpc]`` optional extra (same scipy dependency as MILP)::

    pip install ezcross-engine[mpc]

Migration note
--------------
The algorithm body will be ported from:
    backend/app/services/optimization/algorithms/mpc.py
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.results import AlgorithmMetadata, Solution

if TYPE_CHECKING:
    from ezcross_engine.data import ForecastBundle
    from ezcross_engine.district import District

try:
    import scipy.optimize  # noqa: F401
    _SCIPY_AVAILABLE = True
except ImportError:
    _SCIPY_AVAILABLE = False

_DEFAULT_PREDICTION_WINDOW = 24   # hours
_DEFAULT_CONTROL_STEP = 4         # hours


class MPCDispatch(OptimizationAlgorithm):
    """Receding-horizon Model Predictive Control dispatch.

    Solves a MILP over a ``prediction_window``-hour lookahead at each
    ``control_step``-hour interval, applying only the first control step
    before re-optimising. Handles forecast uncertainty better than a single
    batch MILP.

    Parameters
    ----------
    prediction_window:
        Lookahead horizon for each MPC solve (hours). Default 24.
    control_step:
        Number of hours applied before re-solving. Default 4.
    solver:
        Underlying MILP solver backend passed to MILPDispatch.
    """

    def __init__(
        self,
        prediction_window: int = _DEFAULT_PREDICTION_WINDOW,
        control_step: int = _DEFAULT_CONTROL_STEP,
        solver: str = "scipy",
    ) -> None:
        if not _SCIPY_AVAILABLE:
            raise ImportError(
                "MPCDispatch requires scipy. Install it with: "
                "pip install ezcross-engine[mpc]"
            )
        self._prediction_window = prediction_window
        self._control_step = control_step
        self._solver = solver

    @property
    def name(self) -> str:
        return "mpc"

    def solve(self, district: "District", forecast: "ForecastBundle") -> Solution:
        """Run rolling-horizon MPC over the full horizon.

        .. note::
            Implementation will be migrated from
            ``backend/app/services/optimization/algorithms/mpc.py``.
            Raises ``NotImplementedError`` until migration is complete.
        """
        raise NotImplementedError(
            "MPCDispatch.solve() will be implemented during algorithm migration. "
            "Use RuleBasedDispatch for now."
        )

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(
            name=self.name,
            description=f"Receding-horizon MPC: {self._prediction_window}h prediction, "
            f"{self._control_step}h control step.",
            solver=self._solver,
            supports_multi_building=True,
            supports_rl_step=True,
            requires_extras=("mpc",),
            extra_info={
                "prediction_window": self._prediction_window,
                "control_step": self._control_step,
            },
        )
