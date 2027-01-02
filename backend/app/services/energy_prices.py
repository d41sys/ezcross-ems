"""The prices of energy that every engine gets, and what a run costs at them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from ezcross_engine import Scenario, run_optimization

FLAT_IMPORT_EUR_KWH = 0.25
FLAT_EXPORT_EUR_KWH = 0.08


@dataclass(frozen=True)
class EnergyPrices:
    """What a kWh costs and earns in each hour of a run."""

    import_eur_kwh: np.ndarray
    export_eur_kwh: np.ndarray
    from_file: bool

    def cost(self, solution: Any) -> float | None:
        """What the meter of the whole community costs at these prices."""
        flows = solution.sequences
        if "grid_import_kw" not in flows or "grid_export_kw" not in flows:
            return None
        bought = np.asarray(flows["grid_import_kw"].values, dtype=float)
        sold = np.asarray(flows["grid_export_kw"].values, dtype=float)
        hours = len(bought)
        return float(
            bought @ self.import_eur_kwh[:hours] - sold @ self.export_eur_kwh[:hours]
        )

    def summary(self) -> dict[str, float | str]:
        """Kept with a run. Costs compare only between runs that have the same one."""
        return {
            "source": "file" if self.from_file else "flat",
            "importEurPerKwh": round(float(self.import_eur_kwh.mean()), 6),
            "exportEurPerKwh": round(float(self.export_eur_kwh.mean()), 6),
        }


def energy_prices(
    uploaded: Sequence[float] | np.ndarray | None, hours: int
) -> EnergyPrices:
    """Energy is sold at the price of the file, or at a flat price without one.

    A file of quarter hours is averaged to hours, one in EUR/MWh is read as that, and
    the hours after its end have the flat price.
    """
    if hours <= 0:
        raise ValueError("The prices of a run need at least one hour")
    bought = np.full(hours, FLAT_IMPORT_EUR_KWH)
    sold = np.full(hours, FLAT_EXPORT_EUR_KWH)
    file = np.asarray([] if uploaded is None else uploaded, dtype=float).reshape(-1)
    if file.size == 0:
        return EnergyPrices(bought, sold, from_file=False)
    if not np.isfinite(file).all():
        raise ValueError("The price file contains non-finite values (NaN/Inf)")
    if file.size >= 4 * hours:
        file = file[: 4 * hours].reshape(hours, 4).mean(axis=1)
    file = file[:hours]
    if file.mean() > 10.0:
        file = file / 1000.0
    bought[: file.size] = file
    sold[: file.size] = file
    return EnergyPrices(bought, sold, from_file=True)


def cost_without_batteries(scenario: Scenario, prices: EnergyPrices) -> float | None:
    """What the same buildings pay when none of them has a battery.

    None when the grid can not carry them then: a bill for less energy is no comparison.
    """
    buildings = tuple(
        building.model_copy(update={"battery": None})
        for building in scenario.district.buildings
    )
    district = scenario.district.model_copy(update={"buildings": buildings})
    bare = scenario.model_copy(update={"district": district})
    solution = run_optimization(bare, algorithm="rule_based")
    return None if solution.status.value == "infeasible" else prices.cost(solution)
