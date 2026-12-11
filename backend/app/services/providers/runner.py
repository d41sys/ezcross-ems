"""Unified execution runner for any registered ``AlgorithmProvider``."""

from __future__ import annotations

import inspect
import math
import time
from datetime import UTC, datetime

from app.schemas.provider import (
    AlgorithmProgressUpdate,
    AlgorithmRunRequest,
    AlgorithmRunResult,
    ProviderDescriptor,
    ProviderRunStatus,
)
from app.services.providers.base import (
    AlgorithmProvider,
    CancellationToken,
    ProgressCallback,
    ProviderCancelledError,
    ProviderValidationError,
)
from app.services.providers.registry import ProviderRegistry


class ProviderRunner:
    """Runs any ``AlgorithmProvider`` through one provider-agnostic lifecycle.

    The runner contains zero provider-specific branches: adding a new provider
    only requires registering it in ``ProviderRegistry``.
    """

    def __init__(self, registry: ProviderRegistry) -> None:
        self._registry = registry

    def _resolve_provider(self, request: AlgorithmRunRequest) -> AlgorithmProvider:
        if request.provider_id is not None:
            return self._registry.get(request.provider_id)
        return self._registry.resolve_for_algorithm(
            request.algorithm_id,
            service_kind=request.service_kind,
        )

    @staticmethod
    def _validate_contract(
        descriptor: ProviderDescriptor,
        request: AlgorithmRunRequest,
    ) -> None:
        if request.service_kind != descriptor.service_kind:
            raise ProviderValidationError(
                f"Provider '{descriptor.provider_id}' serves "
                f"'{descriptor.service_kind.value}', not "
                f"'{request.service_kind.value}'"
            )
        if descriptor.algorithms and request.algorithm_id not in descriptor.algorithms:
            raise ProviderValidationError(
                f"Algorithm '{request.algorithm_id}' is not advertised by "
                f"provider '{descriptor.provider_id}'"
            )

    @staticmethod
    def _normalize_progress(
        update: AlgorithmProgressUpdate,
        *,
        run_id: str,
        provider_id: str,
    ) -> AlgorithmProgressUpdate:
        if not isinstance(update, AlgorithmProgressUpdate):
            raise TypeError(
                "Progress update must be an AlgorithmProgressUpdate instance"
            )
        pct = float(update.progress_pct)
        if not math.isfinite(pct):
            raise ValueError("progress_pct must be finite")
        clamped_pct = min(100.0, max(0.0, pct))
        return update.model_copy(
            update={
                "run_id": run_id,
                "provider_id": provider_id,
                "progress_pct": clamped_pct,
            }
        )

    async def run(
        self,
        request: AlgorithmRunRequest,
        on_progress: ProgressCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> AlgorithmRunResult:
        """Execute a run request against its registered provider."""
        provider = self._resolve_provider(request)
        descriptor = provider.descriptor()
        provider_id = descriptor.provider_id
        effective_request = (
            request
            if request.provider_id == provider_id
            else request.model_copy(update={"provider_id": provider_id})
        )

        self._validate_contract(descriptor, effective_request)
        try:
            provider.validate_request(effective_request)
        except ProviderValidationError:
            raise
        except ValueError as exc:
            raise ProviderValidationError(str(exc)) from exc

        token = cancel_token if cancel_token is not None else CancellationToken()
        started_at = datetime.now(UTC)
        start_mono = time.monotonic()
        last_progress_pct = 0.0
        last_status: ProviderRunStatus = ProviderRunStatus.QUEUED

        async def _emit(update: AlgorithmProgressUpdate) -> None:
            nonlocal last_progress_pct, last_status
            normalized = self._normalize_progress(
                update,
                run_id=effective_request.run_id,
                provider_id=provider_id,
            )
            last_progress_pct = normalized.progress_pct
            last_status = normalized.status
            if on_progress is not None:
                maybe_awaitable = on_progress(normalized)
                if inspect.isawaitable(maybe_awaitable):
                    await maybe_awaitable

        async def _emit_terminal_best_effort(
            status: ProviderRunStatus,
            *,
            progress_pct: float,
            stage: str,
            message: str,
        ) -> None:
            try:
                await _emit(
                    AlgorithmProgressUpdate(
                        run_id=effective_request.run_id,
                        provider_id=provider_id,
                        status=status,
                        progress_pct=progress_pct,
                        stage=stage,
                        message=message,
                    )
                )
            except Exception:
                # Terminal result normalization must not fail if a subscriber
                # raises during final status notification.
                pass

        try:
            token.raise_if_cancelled()
            await _emit(
                AlgorithmProgressUpdate(
                    run_id=effective_request.run_id,
                    provider_id=provider_id,
                    status=ProviderRunStatus.RUNNING,
                    progress_pct=0.0,
                    stage="starting",
                    message=f"Starting {effective_request.algorithm_id} on {provider_id}",
                )
            )

            raw_result = await provider.execute(effective_request, _emit, token)
            if not isinstance(raw_result, AlgorithmRunResult):
                raise TypeError(
                    f"Provider '{provider_id}' returned "
                    f"'{type(raw_result).__name__}', expected AlgorithmRunResult"
                )
            if raw_result.run_id != effective_request.run_id:
                raise ValueError(
                    f"Provider '{provider_id}' returned mismatched run_id "
                    f"'{raw_result.run_id}' (expected '{effective_request.run_id}')"
                )
            if raw_result.provider_id != provider_id:
                raise ValueError(
                    f"Provider '{provider_id}' returned mismatched provider_id "
                    f"'{raw_result.provider_id}'"
                )
            if raw_result.algorithm_id != effective_request.algorithm_id:
                raise ValueError(
                    f"Provider '{provider_id}' returned mismatched algorithm_id "
                    f"'{raw_result.algorithm_id}' "
                    f"(expected '{effective_request.algorithm_id}')"
                )

            finished_at = raw_result.finished_at or datetime.now(UTC)
            duration_seconds = (
                raw_result.duration_seconds
                if raw_result.duration_seconds is not None
                else round(max(0.0, time.monotonic() - start_mono), 6)
            )
            normalized_result = AlgorithmRunResult.model_validate(
                raw_result.model_copy(
                    update={
                        "started_at": raw_result.started_at or started_at,
                        "finished_at": finished_at,
                        "duration_seconds": duration_seconds,
                    }
                ).model_dump()
            )

            if normalized_result.status == ProviderRunStatus.COMPLETED and not (
                last_status == ProviderRunStatus.COMPLETED
                and last_progress_pct == 100.0
            ):
                await _emit_terminal_best_effort(
                    ProviderRunStatus.COMPLETED,
                    progress_pct=100.0,
                    stage="completed",
                    message=f"Completed {effective_request.algorithm_id}",
                )
            return normalized_result

        except ProviderCancelledError as exc:
            finished_at = datetime.now(UTC)
            duration_seconds = round(max(0.0, time.monotonic() - start_mono), 6)
            cancel_message = str(exc) or "Run cancelled"
            await _emit_terminal_best_effort(
                ProviderRunStatus.CANCELLED,
                progress_pct=last_progress_pct,
                stage="cancelled",
                message=cancel_message,
            )
            return AlgorithmRunResult(
                run_id=effective_request.run_id,
                provider_id=provider_id,
                algorithm_id=effective_request.algorithm_id,
                status=ProviderRunStatus.CANCELLED,
                error=cancel_message,
                started_at=started_at,
                finished_at=finished_at,
                duration_seconds=duration_seconds,
            )

        except Exception as exc:
            finished_at = datetime.now(UTC)
            duration_seconds = round(max(0.0, time.monotonic() - start_mono), 6)
            error_message = f"{type(exc).__name__}: {exc}"
            await _emit_terminal_best_effort(
                ProviderRunStatus.FAILED,
                progress_pct=last_progress_pct,
                stage="failed",
                message=error_message,
            )
            return AlgorithmRunResult(
                run_id=effective_request.run_id,
                provider_id=provider_id,
                algorithm_id=effective_request.algorithm_id,
                status=ProviderRunStatus.FAILED,
                error=error_message,
                started_at=started_at,
                finished_at=finished_at,
                duration_seconds=duration_seconds,
            )
