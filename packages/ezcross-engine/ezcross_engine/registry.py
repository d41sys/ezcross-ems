"""Public engine and algorithm metadata."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EngineInfo:
    id: str
    name: str
    description: str


@dataclass(frozen=True)
class AlgorithmInfo:
    id: str
    name: str
    description: str
    service: str
    engine_id: str


_ENGINES: tuple[EngineInfo, ...] = (
    EngineInfo(
        id="ezcross",
        name="ezcross-engine",
        description="In-house district energy optimisation and forecasting engine",
    ),
)

_ALGORITHMS: tuple[AlgorithmInfo, ...] = (
    AlgorithmInfo(
        id="rule_based",
        name="Rule-Based Dispatch",
        description="Heuristic rule-based dispatcher",
        service="optimisation",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="ai_dispatch",
        name="AI Dispatch",
        description="Deterministic tabular Q-learning battery dispatcher",
        service="optimisation",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="milp",
        name="MILP",
        description="Mixed-integer linear programme (scipy/HiGHS)",
        service="optimisation",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="mpc",
        name="MPC",
        description="Model predictive control (rolling horizon)",
        service="optimisation",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="district_milp",
        name="District MILP",
        description="Multi-building LEC coordination with shared transformer (Pyomo MILP)",
        service="optimisation",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="day_ahead_aggregator",
        name="Day-Ahead Aggregator",
        description="Bilevel multi-building aggregator coordination with customer bill protection and exact HiGHS optimization",
        service="optimisation",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="qmix",
        name="QMIX (Multi-Agent RL)",
        description="Multi-agent RL for LEC battery coordination with monotonic mixing (PyTorch)",
        service="optimisation",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="lstm",
        name="LSTM Forecasting",
        description=(
            "Demo recurrent neural-network forecaster for day-ahead load forecasting"
        ),
        service="forecasting",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="tide",
        name="TiDE Forecasting",
        description=(
            "Time-series Dense Encoder — linear-attention model for multi-step "
            "day-ahead load forecasting. Supports multi-day rolling forecasts."
        ),
        service="forecasting",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="gru",
        name="GRU Forecasting",
        description=(
            "Gated recurrent-unit forecaster for multi-step load, heat, and "
            "price-aware forecasting."
        ),
        service="forecasting",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="xgboost",
        name="XGBoost Forecasting",
        description=(
            "Gradient-boosted tree forecaster for lagged time-series and "
            "exogenous feature inputs."
        ),
        service="forecasting",
        engine_id="ezcross",
    ),
)


def list_engines() -> list[EngineInfo]:
    """Return all registered engines."""
    return list(_ENGINES)


def list_algorithms(
    engine_id: str | None = None,
    service: str | None = None,
) -> list[AlgorithmInfo]:
    """Return algorithms, optionally filtered by engine_id and/or service."""
    results = list(_ALGORITHMS)
    if engine_id is not None:
        results = [
            algorithm for algorithm in results if algorithm.engine_id == engine_id
        ]
    if service is not None:
        results = [algorithm for algorithm in results if algorithm.service == service]
    return results
