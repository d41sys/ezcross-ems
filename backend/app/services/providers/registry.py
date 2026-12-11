"""Thread-safe dynamic registry for local algorithm providers."""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Awaitable, Callable
from functools import lru_cache

from app.schemas.provider import (
    AlgorithmRunRequest,
    AlgorithmRunResult,
    ProviderCapability,
    ProviderDescriptor,
    ProviderServiceKind,
)
from app.services.engine_registry import AlgorithmInfo, list_algorithms, list_engines
from app.services.providers.base import (
    AlgorithmProvider,
    CancellationToken,
    ProgressCallback,
    ProviderNotFoundError,
    ProviderRegistrationError,
    ProviderValidationError,
)

LocalProviderExecutor = Callable[
    [AlgorithmRunRequest, ProgressCallback, CancellationToken],
    Awaitable[AlgorithmRunResult],
]

_SERVICE_KIND_ALIASES: dict[str, ProviderServiceKind] = {
    "simulation": ProviderServiceKind.SIMULATION,
    "optimization": ProviderServiceKind.OPTIMIZATION,
    "optimisation": ProviderServiceKind.OPTIMIZATION,
    "forecasting": ProviderServiceKind.FORECASTING,
    "explanation": ProviderServiceKind.EXPLANATION,
}


def normalize_service_kind(raw_service: str) -> ProviderServiceKind | None:
    """Map engine registry service labels (including UK spelling) to canonical enum."""
    return _SERVICE_KIND_ALIASES.get(raw_service.strip().lower())


class LocalEngineProvider:
    """Descriptor-backed local adapter for built-in ezcross-ems engines.

    Honors ADR 0016: execution is strictly local; validated TU/e algorithms may
    be marked ``publishable_to_ioe=True`` for publication metadata without ever
    submitting jobs to the IoE platform.
    """

    def __init__(
        self,
        descriptor: ProviderDescriptor,
        *,
        executor: LocalProviderExecutor | None = None,
    ) -> None:
        self._descriptor = descriptor
        self._executor = executor

    def descriptor(self) -> ProviderDescriptor:
        return self._descriptor

    def validate_request(self, request: AlgorithmRunRequest) -> None:
        if request.service_kind != self._descriptor.service_kind:
            raise ProviderValidationError(
                f"Provider '{self._descriptor.provider_id}' serves "
                f"'{self._descriptor.service_kind.value}', not "
                f"'{request.service_kind.value}'"
            )
        if (
            self._descriptor.algorithms
            and request.algorithm_id not in self._descriptor.algorithms
        ):
            raise ProviderValidationError(
                f"Algorithm '{request.algorithm_id}' is not supported by "
                f"provider '{self._descriptor.provider_id}'"
            )

    async def execute(
        self,
        request: AlgorithmRunRequest,
        on_progress: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> AlgorithmRunResult:
        cancel_token.raise_if_cancelled()
        if self._executor is None:
            raise NotImplementedError(
                f"Local provider '{self._descriptor.provider_id}' has no execution "
                f"handler bound for algorithm '{request.algorithm_id}'"
            )
        return await self._executor(request, on_progress, cancel_token)


class ProviderRegistry:
    """Thread-safe registry managing ``AlgorithmProvider`` instances."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._providers: dict[str, AlgorithmProvider] = {}

    def register(
        self,
        provider: AlgorithmProvider,
        replace: bool = False,
    ) -> ProviderDescriptor:
        """Register a provider after verifying ``AlgorithmProvider`` conformance."""
        if not isinstance(provider, AlgorithmProvider):
            raise ProviderRegistrationError(
                f"Object of type '{type(provider).__name__}' does not implement "
                "AlgorithmProvider protocol"
            )
        for method_name in ("descriptor", "validate_request", "execute"):
            if not callable(getattr(provider, method_name, None)):
                raise ProviderRegistrationError(
                    f"Provider '{type(provider).__name__}' is missing callable "
                    f"method '{method_name}'"
                )

        desc = provider.descriptor()
        if not isinstance(desc, ProviderDescriptor):
            raise ProviderRegistrationError(
                f"Provider '{type(provider).__name__}.descriptor()' must return "
                "ProviderDescriptor"
            )

        with self._lock:
            if desc.provider_id in self._providers and not replace:
                raise ProviderRegistrationError(
                    f"Provider '{desc.provider_id}' is already registered"
                )
            self._providers[desc.provider_id] = provider
        return desc

    def unregister(self, provider_id: str) -> None:
        """Remove a registered provider by ID."""
        with self._lock:
            if provider_id not in self._providers:
                raise ProviderNotFoundError(
                    f"Provider '{provider_id}' is not registered"
                )
            del self._providers[provider_id]

    def get(self, provider_id: str) -> AlgorithmProvider:
        """Look up a registered provider by ID."""
        with self._lock:
            provider = self._providers.get(provider_id)
            if provider is None:
                raise ProviderNotFoundError(
                    f"Provider '{provider_id}' is not registered"
                )
            return provider

    def list_providers(
        self,
        service_kind: ProviderServiceKind | None = None,
    ) -> list[ProviderDescriptor]:
        """Return descriptors of registered providers, sorted by ``provider_id``."""
        with self._lock:
            descriptors = [
                provider.descriptor() for provider in self._providers.values()
            ]
        if service_kind is not None:
            descriptors = [d for d in descriptors if d.service_kind == service_kind]
        descriptors.sort(key=lambda d: d.provider_id)
        return descriptors

    def resolve_for_algorithm(
        self,
        algorithm_id: str,
        service_kind: ProviderServiceKind | None = None,
    ) -> AlgorithmProvider:
        """Resolve the first registered provider supporting ``algorithm_id``."""
        with self._lock:
            ordered = sorted(self._providers.items(), key=lambda item: item[0])
            for _, provider in ordered:
                desc = provider.descriptor()
                if service_kind is not None and desc.service_kind != service_kind:
                    continue
                if algorithm_id in desc.algorithms:
                    return provider

        if service_kind is not None:
            raise ProviderNotFoundError(
                f"No provider registered for algorithm '{algorithm_id}' "
                f"with service_kind '{service_kind.value}'"
            )
        raise ProviderNotFoundError(
            f"No provider registered for algorithm '{algorithm_id}'"
        )


def build_default_provider_registry() -> ProviderRegistry:
    """Create a fresh ``ProviderRegistry`` populated from local engine metadata."""
    registry = ProviderRegistry()
    engines = list_engines()
    algorithms = list_algorithms()

    grouped: dict[tuple[str, ProviderServiceKind], list[AlgorithmInfo]] = defaultdict(
        list
    )
    for algo in algorithms:
        service_kind = normalize_service_kind(algo.service)
        if service_kind is None:
            continue
        grouped[(algo.engine_id, service_kind)].append(algo)

    engines_by_id = {engine.id: engine for engine in engines}
    for (engine_id, service_kind), group_algos in sorted(
        grouped.items(), key=lambda item: (item[0][0], item[0][1].value)
    ):
        engine = engines_by_id.get(engine_id)
        engine_name = engine.name if engine is not None else engine_id
        engine_description = engine.description if engine is not None else ""
        capabilities = [
            ProviderCapability(
                algorithm_id=algo.id,
                name=algo.name,
                service_kind=service_kind,
                description=algo.description,
                supports_cancel=True,
                supports_progress=True,
                publishable_to_ioe=True,
            )
            for algo in group_algos
        ]
        descriptor = ProviderDescriptor(
            provider_id=f"{engine_id}-{service_kind.value}",
            name=f"{engine_name} ({service_kind.value})",
            version="1.0.0",
            service_kind=service_kind,
            algorithms=[algo.id for algo in group_algos],
            capabilities=capabilities,
            supports_cancel=True,
            supports_progress=True,
            publishable_to_ioe=True,
            description=engine_description,
        )
        registry.register(LocalEngineProvider(descriptor))

    return registry


@lru_cache(maxsize=1)
def get_default_provider_registry() -> ProviderRegistry:
    """Return the process-wide default local provider registry."""
    return build_default_provider_registry()
