"""Public engine and algorithm metadata."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "AlgorithmInfo",
    "EngineInfo",
    "list_algorithms",
    "list_engines",
]


def _require_non_empty_str(value: object, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a str, got {type(value).__name__}")
    if not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


@dataclass(frozen=True, slots=True)
class EngineInfo:
    id: str
    name: str
    description: str

    def __post_init__(self) -> None:
        _require_non_empty_str(self.id, field_name="EngineInfo.id")
        _require_non_empty_str(self.name, field_name="EngineInfo.name")
        _require_non_empty_str(self.description, field_name="EngineInfo.description")


@dataclass(frozen=True, slots=True)
class AlgorithmInfo:
    id: str
    name: str
    description: str
    service: str
    engine_id: str

    def __post_init__(self) -> None:
        _require_non_empty_str(self.id, field_name="AlgorithmInfo.id")
        _require_non_empty_str(self.name, field_name="AlgorithmInfo.name")
        _require_non_empty_str(self.description, field_name="AlgorithmInfo.description")
        _require_non_empty_str(self.service, field_name="AlgorithmInfo.service")
        _require_non_empty_str(self.engine_id, field_name="AlgorithmInfo.engine_id")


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
        description=(
            "Multi-building LEC coordination with shared transformer (Pyomo MILP)"
        ),
        service="optimisation",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="day_ahead_aggregator",
        name="Day-Ahead Aggregator",
        description=(
            "Bilevel multi-building aggregator coordination with customer bill "
            "protection and exact HiGHS optimization"
        ),
        service="optimisation",
        engine_id="ezcross",
    ),
    AlgorithmInfo(
        id="qmix",
        name="QMIX (Multi-Agent RL)",
        description=(
            "Multi-agent RL for LEC battery coordination with monotonic mixing "
            "(PyTorch)"
        ),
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


def _validate_catalog(
    engines: tuple[EngineInfo, ...],
    algorithms: tuple[AlgorithmInfo, ...],
) -> None:
    engine_ids: set[str] = set()
    for engine in engines:
        if engine.id in engine_ids:
            raise ValueError(f"Duplicate engine id {engine.id!r}")
        engine_ids.add(engine.id)

    algo_keys: set[tuple[str, str, str]] = set()
    for algorithm in algorithms:
        if algorithm.engine_id not in engine_ids:
            raise ValueError(
                f"Algorithm {algorithm.id!r} references unknown engine "
                f"{algorithm.engine_id!r}"
            )
        key = (algorithm.engine_id, algorithm.service, algorithm.id)
        if key in algo_keys:
            raise ValueError(f"Duplicate algorithm registration {key!r}")
        algo_keys.add(key)


_validate_catalog(_ENGINES, _ALGORITHMS)


def list_engines() -> list[EngineInfo]:
    """Return a fresh list of all registered engines."""
    return list(_ENGINES)


def list_algorithms(
    engine_id: str | None = None,
    service: str | None = None,
) -> list[AlgorithmInfo]:
    """Return a fresh list of algorithms, filtered by engine_id and/or service."""
    if engine_id is not None and not isinstance(engine_id, str):
        raise TypeError(
            f"engine_id must be a str or None, got {type(engine_id).__name__}"
        )
    if service is not None and not isinstance(service, str):
        raise TypeError(f"service must be a str or None, got {type(service).__name__}")
    return [
        algorithm
        for algorithm in _ALGORITHMS
        if (engine_id is None or algorithm.engine_id == engine_id)
        and (service is None or algorithm.service == service)
    ]
