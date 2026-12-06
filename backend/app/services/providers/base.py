"""Core protocol, cancellation token, and error types for algorithm providers."""

from __future__ import annotations

import threading
from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

from app.schemas.provider import (
    AlgorithmProgressUpdate,
    AlgorithmRunRequest,
    AlgorithmRunResult,
    ProviderDescriptor,
)


class ProviderError(Exception):
    """Base exception for algorithm provider contract errors."""


class ProviderNotFoundError(ProviderError):
    """Raised when a requested provider or algorithm cannot be resolved."""


class ProviderRegistrationError(ProviderError):
    """Raised when registering an invalid or duplicate provider."""


class ProviderValidationError(ProviderError):
    """Raised when a run request fails contract or provider validation."""


class ProviderCancelledError(ProviderError):
    """Raised when a provider run is cooperatively cancelled."""


JobCancelledError = ProviderCancelledError


class CancellationToken:
    """Thread- and async-safe cooperative cancellation token for provider runs."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason: str | None = None

    def cancel(self, reason: str | None = None) -> None:
        """Mark the token as cancelled with an optional human-readable reason."""
        with self._lock:
            if reason is not None and self._reason is None:
                self._reason = reason
            self._event.set()

    @property
    def is_cancelled(self) -> bool:
        """Return ``True`` once ``cancel()`` has been called."""
        return self._event.is_set()

    @property
    def reason(self) -> str | None:
        """Return the cancellation reason, if one was supplied."""
        with self._lock:
            return self._reason

    def raise_if_cancelled(self) -> None:
        """Raise ``ProviderCancelledError`` if cancellation was requested."""
        if self._event.is_set():
            raise ProviderCancelledError(self.reason or "Run cancelled")


ProgressCallback = Callable[[AlgorithmProgressUpdate], Awaitable[None] | None]


@runtime_checkable
class AlgorithmProvider(Protocol):
    """Protocol implemented by every local algorithm provider.

    Adding a new provider only requires implementing these three methods and
    registering the instance in ``ProviderRegistry`` — no changes to the job
    runner are needed.
    """

    def descriptor(self) -> ProviderDescriptor:
        """Return immutable metadata describing this provider and its algorithms."""
        ...

    def validate_request(self, request: AlgorithmRunRequest) -> None:
        """Validate provider-specific constraints before execution begins.

        Raises:
            ProviderValidationError: If the request cannot be executed.
        """
        ...

    async def execute(
        self,
        request: AlgorithmRunRequest,
        on_progress: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> AlgorithmRunResult:
        """Execute a run request, emitting normalized progress updates."""
        ...
