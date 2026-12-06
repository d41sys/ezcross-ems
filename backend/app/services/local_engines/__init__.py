"""Local calculation engines wrapped behind the unified job contract (Issue #31)."""

from app.services.local_engines.contract import (
    TERMINAL_STATUSES,
    CancellationToken,
    EngineCancelledError,
    EngineCapability,
    EngineDescriptor,
    EngineJobStatus,
    EngineNotFoundError,
    EngineProgressEvent,
    EngineRunRequest,
    EngineRunResult,
    EngineValidationError,
    LocalEngineError,
    LocalEngineJobRunner,
    LocalEngineProtocol,
    ProgressCallback,
    emit_progress,
    normalize_capability,
)
from app.services.local_engines.forecasting_engine import (
    FORECASTING_ALGORITHMS,
    LocalForecastingEngine,
)
from app.services.local_engines.optimisation_engine import (
    OPTIMISATION_ALGORITHMS,
    LocalOptimisationEngine,
)
from app.services.local_engines.registry import (
    LocalEngineRegistry,
    build_default_local_engine_registry,
    get_default_local_engine_registry,
)
from app.services.local_engines.simulation_engine import (
    SIMULATION_ALGORITHMS,
    LocalSimulationEngine,
)

__all__ = [
    "FORECASTING_ALGORITHMS",
    "OPTIMISATION_ALGORITHMS",
    "SIMULATION_ALGORITHMS",
    "TERMINAL_STATUSES",
    "CancellationToken",
    "EngineCancelledError",
    "EngineCapability",
    "EngineDescriptor",
    "EngineJobStatus",
    "EngineNotFoundError",
    "EngineProgressEvent",
    "EngineRunRequest",
    "EngineRunResult",
    "EngineValidationError",
    "LocalEngineError",
    "LocalEngineJobRunner",
    "LocalEngineProtocol",
    "LocalEngineRegistry",
    "LocalForecastingEngine",
    "LocalOptimisationEngine",
    "LocalSimulationEngine",
    "ProgressCallback",
    "build_default_local_engine_registry",
    "emit_progress",
    "get_default_local_engine_registry",
    "normalize_capability",
]
