"""
Optimisation algorithm implementations.

Import individual algorithms:

    from ezcross_engine.algorithms import RuleBasedDispatch
    from ezcross_engine.algorithms.milp import MILPDispatch   # requires [milp]
    from ezcross_engine.algorithms.mpc  import MPCDispatch    # requires [mpc]
"""

from ezcross_engine.algorithms.ai_dispatch import SimpleAIDispatch
from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.algorithms.day_ahead_aggregator import DayAheadAggregator
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch

__all__ = [
    "DayAheadAggregator",
    "OptimizationAlgorithm",
    "RuleBasedDispatch",
    "SimpleAIDispatch",
]
