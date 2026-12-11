"""Thread-safe registry for local calculation engines (simulation, optimisation, forecasting)."""

from __future__ import annotations

import threading
from functools import lru_cache

from app.services.local_engines.contract import (
    CancellationToken,
    EngineCapability,
    EngineDescriptor,
    EngineJobStatus,
    EngineNotFoundError,
    EngineProgressEvent,
    EngineRunRequest,
    EngineRunResult,
    EngineValidationError,
    LocalEngineJobRunner,
    LocalEngineProtocol,
    ProgressCallback,
    normalize_capability,
)
from app.services.local_engines.forecasting_engine import LocalForecastingEngine
from app.services.local_engines.optimisation_engine import LocalOptimisationEngine
from app.services.local_engines.simulation_engine import LocalSimulationEngine


class LocalEngineRegistry:
    """Registry managing local engines and dispatching jobs via ``LocalEngineJobRunner``."""

    def __init__(self, runner: LocalEngineJobRunner | None = None) -> None:
        self._lock = threading.RLock()
        self._engines: dict[str, LocalEngineProtocol] = {}
        self._runner = runner if runner is not None else LocalEngineJobRunner()

    @property
    def runner(self) -> LocalEngineJobRunner:
        """Return the underlying ``LocalEngineJobRunner``."""
        return self._runner

    def register(
        self,
        engine: LocalEngineProtocol,
        *,
        replace: bool = False,
    ) -> EngineDescriptor:
        """Register an engine after checking ``LocalEngineProtocol`` conformance."""
        if not isinstance(engine, LocalEngineProtocol):
            raise EngineValidationError(
                f"Object of type '{type(engine).__name__}' does not implement "
                "LocalEngineProtocol"
            )
        descriptor = engine.describe()
        if not isinstance(descriptor, EngineDescriptor):
            raise EngineValidationError(
                f"Engine '{type(engine).__name__}.describe()' must return EngineDescriptor"
            )

        with self._lock:
            if descriptor.engine_id in self._engines and not replace:
                raise EngineValidationError(
                    f"Engine '{descriptor.engine_id}' is already registered"
                )
            self._engines[descriptor.engine_id] = engine
        return descriptor

    def unregister(self, engine_id: str) -> None:
        """Remove a registered engine by ``engine_id``."""
        with self._lock:
            if engine_id not in self._engines:
                raise EngineNotFoundError(f"Engine '{engine_id}' is not registered")
            del self._engines[engine_id]

    def get(self, engine_id: str) -> LocalEngineProtocol:
        """Look up a registered engine by ``engine_id``."""
        with self._lock:
            engine = self._engines.get(engine_id)
            if engine is None:
                raise EngineNotFoundError(f"Engine '{engine_id}' is not registered")
            return engine

    def get_by_capability(self, capability: str) -> LocalEngineProtocol:
        """Resolve the first registered engine providing ``capability``."""
        try:
            normalized = normalize_capability(capability)
        except EngineValidationError as exc:
            raise EngineNotFoundError(str(exc)) from exc

        with self._lock:
            for engine_id in sorted(self._engines.keys()):
                engine = self._engines[engine_id]
                if engine.describe().capability == normalized:
                    return engine
        raise EngineNotFoundError(
            f"No local engine registered for capability '{normalized}'"
        )

    def resolve(self, request: EngineRunRequest) -> LocalEngineProtocol:
        """Resolve the target engine for ``request`` by explicit ID or capability."""
        if request.engine_id is not None:
            return self.get(request.engine_id)

        with self._lock:
            candidates = [
                self._engines[eid]
                for eid in sorted(self._engines.keys())
                if self._engines[eid].describe().capability == request.capability
            ]

        if not candidates:
            raise EngineNotFoundError(
                f"No local engine registered for capability '{request.capability}'"
            )

        for candidate in candidates:
            if request.algorithm in candidate.describe().algorithms:
                return candidate
        # Return primary capability engine so validate_inputs produces structured failure
        return candidates[0]

    def list_engines(
        self,
        capability: str | None = None,
    ) -> list[EngineDescriptor]:
        """List descriptors for registered engines, optionally filtered by capability."""
        target: EngineCapability | None = None
        if capability is not None:
            target = normalize_capability(capability)

        with self._lock:
            descriptors = [engine.describe() for engine in self._engines.values()]
        if target is not None:
            descriptors = [d for d in descriptors if d.capability == target]
        descriptors.sort(key=lambda d: d.engine_id)
        return descriptors

    def list_capabilities(self) -> list[EngineCapability]:
        """Return sorted unique capabilities offered by registered engines."""
        with self._lock:
            caps: set[EngineCapability] = {
                engine.describe().capability for engine in self._engines.values()
            }
        return sorted(caps)

    def submit(
        self,
        request: EngineRunRequest,
        *,
        progress_cb: ProgressCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> str:
        """Resolve the engine and submit a background job through ``LocalEngineJobRunner``."""
        engine = self.resolve(request)
        return self._runner.submit(
            engine,
            request,
            progress_cb=progress_cb,
            cancel_token=cancel_token,
        )

    async def run(
        self,
        request: EngineRunRequest,
        *,
        progress_cb: ProgressCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> EngineRunResult:
        """Resolve the engine, execute a job, and await its terminal ``EngineRunResult``."""
        engine = self.resolve(request)
        return await self._runner.run_job(
            engine,
            request,
            progress_cb=progress_cb,
            cancel_token=cancel_token,
        )

    async def wait(self, job_id: str) -> EngineRunResult:
        """Await completion of a job submitted through this registry."""
        return await self._runner.wait(job_id)

    def cancel(self, job_id: str, reason: str | None = None) -> bool:
        """Cooperatively cancel a running job."""
        return self._runner.cancel(job_id, reason=reason)

    def get_job_status(self, job_id: str) -> EngineJobStatus:
        """Return current status of ``job_id``."""
        return self._runner.get_status(job_id)

    def get_job_result(self, job_id: str) -> EngineRunResult | None:
        """Return terminal result for ``job_id`` if finished, else ``None``."""
        return self._runner.get_result(job_id)

    def get_job_progress(self, job_id: str) -> list[EngineProgressEvent]:
        """Return recorded progress events for ``job_id``."""
        return self._runner.get_progress_events(job_id)


def build_default_local_engine_registry(
    runner: LocalEngineJobRunner | None = None,
) -> LocalEngineRegistry:
    """Create a fresh ``LocalEngineRegistry`` with simulation, optimisation, and forecasting."""
    registry = LocalEngineRegistry(runner=runner)
    registry.register(LocalSimulationEngine())
    registry.register(LocalOptimisationEngine())
    registry.register(LocalForecastingEngine())
    return registry


@lru_cache(maxsize=1)
def get_default_local_engine_registry() -> LocalEngineRegistry:
    """Return the process-wide default ``LocalEngineRegistry``."""
    return build_default_local_engine_registry()
