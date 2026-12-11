"""Unified algorithm provider contract, registry, and runner."""

from app.schemas.provider import (
    AlgorithmProgressUpdate,
    AlgorithmRunRequest,
    AlgorithmRunResult,
    ProviderCapability,
    ProviderDescriptor,
    ProviderRunStatus,
    ProviderServiceKind,
)
from app.services.providers.base import (
    AlgorithmProvider,
    CancellationToken,
    JobCancelledError,
    ProgressCallback,
    ProviderCancelledError,
    ProviderError,
    ProviderNotFoundError,
    ProviderRegistrationError,
    ProviderValidationError,
)
from app.services.providers.registry import (
    LocalEngineProvider,
    LocalProviderExecutor,
    ProviderRegistry,
    build_default_provider_registry,
    get_default_provider_registry,
    normalize_service_kind,
)
from app.services.providers.runner import ProviderRunner

__all__ = [
    "AlgorithmProgressUpdate",
    "AlgorithmProvider",
    "AlgorithmRunRequest",
    "AlgorithmRunResult",
    "CancellationToken",
    "JobCancelledError",
    "LocalEngineProvider",
    "LocalProviderExecutor",
    "ProgressCallback",
    "ProviderCancelledError",
    "ProviderCapability",
    "ProviderDescriptor",
    "ProviderError",
    "ProviderNotFoundError",
    "ProviderRegistrationError",
    "ProviderRegistry",
    "ProviderRunStatus",
    "ProviderRunner",
    "ProviderServiceKind",
    "ProviderValidationError",
    "build_default_provider_registry",
    "get_default_provider_registry",
    "normalize_service_kind",
]
