"""Contract, registry, runner, and API tests for unified algorithm providers (#30)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from app.schemas.provider import (
    AlgorithmProgressUpdate,
    AlgorithmRunRequest,
    AlgorithmRunResult,
    ProviderCapability,
    ProviderDescriptor,
    ProviderRunStatus,
    ProviderServiceKind,
)
from app.services.engine_registry import list_algorithms
from app.services.providers import (
    AlgorithmProvider,
    CancellationToken,
    JobCancelledError,
    LocalEngineProvider,
    ProgressCallback,
    ProviderCancelledError,
    ProviderNotFoundError,
    ProviderRegistrationError,
    ProviderRegistry,
    ProviderRunner,
    ProviderValidationError,
    build_default_provider_registry,
    get_default_provider_registry,
)


class _StubProvider:
    """Minimal provider implementing AlgorithmProvider for contract testing."""

    def __init__(
        self,
        *,
        provider_id: str,
        service_kind: ProviderServiceKind,
        algorithm_id: str,
        kpis: dict[str, Any],
        baseline_deltas: dict[str, float] | None = None,
        series: dict[str, list[Any]] | None = None,
        fail_with: Exception | None = None,
        steps: int = 2,
    ) -> None:
        self._descriptor = ProviderDescriptor(
            provider_id=provider_id,
            name=f"Stub {service_kind.value.title()} Provider",
            version="1.2.0",
            service_kind=service_kind,
            capabilities=[
                ProviderCapability(
                    algorithm_id=algorithm_id,
                    name=algorithm_id.replace("_", " ").title(),
                    service_kind=service_kind,
                    description=f"Stub {algorithm_id} algorithm",
                    supports_cancel=True,
                    supports_progress=True,
                    publishable_to_ioe=False,
                )
            ],
            supports_cancel=True,
            supports_progress=True,
            publishable_to_ioe=False,
            description=f"Stub provider for {service_kind.value}",
        )
        self._kpis = kpis
        self._baseline_deltas = baseline_deltas or {}
        self._series = series or {"values": [1.0, 2.0, 3.0]}
        self._fail_with = fail_with
        self._steps = steps

    def descriptor(self) -> ProviderDescriptor:
        return self._descriptor

    def validate_request(self, request: AlgorithmRunRequest) -> None:
        if request.parameters.get("reject_me"):
            raise ProviderValidationError("Parameter 'reject_me' is not allowed")

    async def execute(
        self,
        request: AlgorithmRunRequest,
        on_progress: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> AlgorithmRunResult:
        for step in range(1, self._steps + 1):
            cancel_token.raise_if_cancelled()
            pct = (step / (self._steps + 1)) * 100.0
            maybe = on_progress(
                AlgorithmProgressUpdate(
                    run_id=request.run_id,
                    provider_id=self._descriptor.provider_id,
                    status=ProviderRunStatus.RUNNING,
                    progress_pct=pct,
                    stage=f"step_{step}",
                    message=f"Executed step {step}/{self._steps}",
                    metrics_preview={"step": step},
                )
            )
            if maybe is not None:
                await maybe
            await asyncio.sleep(0)

        cancel_token.raise_if_cancelled()
        if self._fail_with is not None:
            raise self._fail_with

        return AlgorithmRunResult(
            run_id=request.run_id,
            provider_id=self._descriptor.provider_id,
            algorithm_id=request.algorithm_id,
            status=ProviderRunStatus.COMPLETED,
            kpis=dict(self._kpis),
            baseline_deltas=dict(self._baseline_deltas),
            series=dict(self._series),
            artifacts=[{"name": "summary.json", "kind": "report"}],
            explanation={"summary": f"Completed {request.algorithm_id}"},
        )


async def test_identical_contract_shape_across_simulation_optimization_and_forecasting() -> (
    None
):
    """Simulation, optimization, and forecasting runs share one request/progress/result shape."""
    registry = ProviderRegistry()
    providers = [
        _StubProvider(
            provider_id="local-sim",
            service_kind=ProviderServiceKind.SIMULATION,
            algorithm_id="thermal_balance",
            kpis={"self_consumption_pct": 64.2},
            baseline_deltas={"self_consumption_pct": 4.1},
        ),
        _StubProvider(
            provider_id="local-opt",
            service_kind=ProviderServiceKind.OPTIMIZATION,
            algorithm_id="milp_dispatch",
            kpis={"total_cost_eur": 128.5},
            baseline_deltas={"total_cost_eur": -19.4},
        ),
        _StubProvider(
            provider_id="local-fcst",
            service_kind=ProviderServiceKind.FORECASTING,
            algorithm_id="tide_load",
            kpis={"mae_kw": 2.3},
            baseline_deltas={"mae_kw": -0.7},
        ),
    ]
    for provider in providers:
        assert isinstance(provider, AlgorithmProvider)
        registry.register(provider)

    runner = ProviderRunner(registry)
    expected_result_keys = set(AlgorithmRunResult.model_fields.keys())
    expected_progress_keys = set(AlgorithmProgressUpdate.model_fields.keys())

    requests = [
        AlgorithmRunRequest(
            run_id=f"run-{p.descriptor().service_kind.value}",
            provider_id=p.descriptor().provider_id,
            algorithm_id=p.descriptor().algorithms[0],
            service_kind=p.descriptor().service_kind,
            environment_id=42,
            workspace_id=7,
            dataset_version="v2026.1",
            parameters={"seed": 1},
            horizon_steps=24,
            timestep_minutes=60,
            baseline_id="baseline-001",
        )
        for p in providers
    ]

    result_key_sets: list[set[str]] = []
    for req in requests:
        updates: list[AlgorithmProgressUpdate] = []
        result = await runner.run(req, on_progress=updates.append)

        assert isinstance(result, AlgorithmRunResult)
        assert result.status == ProviderRunStatus.COMPLETED
        assert result.run_id == req.run_id
        assert result.provider_id == req.provider_id
        assert result.algorithm_id == req.algorithm_id
        assert result.started_at is not None
        assert result.finished_at is not None
        assert result.duration_seconds is not None and result.duration_seconds >= 0.0

        dumped = result.model_dump()
        assert set(dumped.keys()) == expected_result_keys
        result_key_sets.append(set(dumped.keys()))

        # Standardized starting + provider steps + terminal completed update
        assert len(updates) >= 3
        assert updates[0].status == ProviderRunStatus.RUNNING
        assert updates[0].progress_pct == 0.0
        assert updates[-1].status == ProviderRunStatus.COMPLETED
        assert updates[-1].progress_pct == 100.0
        for upd in updates:
            assert set(upd.model_dump().keys()) == expected_progress_keys
            assert 0.0 <= upd.progress_pct <= 100.0
            assert upd.run_id == req.run_id
            assert upd.provider_id == req.provider_id

    assert result_key_sets[0] == result_key_sets[1] == result_key_sets[2]


async def test_custom_provider_added_without_changing_runner_end_to_end() -> None:
    """Registering a brand-new provider works end-to-end with auto-resolution, deltas, and cancellation."""

    class CustomPeakShaverProvider:
        def descriptor(self) -> ProviderDescriptor:
            return ProviderDescriptor(
                provider_id="custom-peak-shaver",
                name="Custom Peak Shaver",
                version="0.9.0",
                service_kind=ProviderServiceKind.OPTIMIZATION,
                algorithms=["peak_shave_v1"],
                supports_cancel=True,
                supports_progress=True,
                publishable_to_ioe=True,
                description="Custom plugin provider added dynamically",
            )

        def validate_request(self, request: AlgorithmRunRequest) -> None:
            limit_kw = request.parameters.get("peak_limit_kw", 10.0)
            if not isinstance(limit_kw, (int, float)) or limit_kw <= 0:
                raise ValueError("peak_limit_kw must be a positive number")

        async def execute(
            self,
            request: AlgorithmRunRequest,
            on_progress: ProgressCallback,
            cancel_token: CancellationToken,
        ) -> AlgorithmRunResult:
            peak_limit = float(request.parameters.get("peak_limit_kw", 10.0))
            for idx, pct in enumerate((25.0, 60.0, 90.0), start=1):
                cancel_token.raise_if_cancelled()
                maybe = on_progress(
                    AlgorithmProgressUpdate(
                        run_id="wrong-run-id-normalized-by-runner",
                        provider_id="wrong-provider-normalized-by-runner",
                        status=ProviderRunStatus.RUNNING,
                        progress_pct=pct,
                        stage=f"iteration_{idx}",
                        message=f"Shaving iteration {idx}",
                        metrics_preview={"peak_kw": peak_limit + (3 - idx)},
                    )
                )
                if maybe is not None:
                    await maybe
                if request.parameters.get("cancel_after_step") == idx:
                    cancel_token.cancel("User requested stop")

            cancel_token.raise_if_cancelled()
            return AlgorithmRunResult(
                run_id=request.run_id,
                provider_id="custom-peak-shaver",
                algorithm_id=request.algorithm_id,
                status=ProviderRunStatus.COMPLETED,
                kpis={"peak_kw": peak_limit, "cost_eur": 41.2},
                baseline_deltas={"peak_kw": -8.5, "cost_eur": -6.3},
                series={"net_load_kw": [peak_limit] * request.horizon_steps},
                artifacts=[{"name": "dispatch.parquet", "rows": request.horizon_steps}],
                explanation={"driver": "battery_discharge_at_peak"},
            )

    registry = ProviderRegistry()
    registry.register(CustomPeakShaverProvider())
    runner = ProviderRunner(registry)

    # 1. Auto-resolve provider by algorithm_id (provider_id omitted) with async callback
    async_updates: list[AlgorithmProgressUpdate] = []

    async def record_progress(update: AlgorithmProgressUpdate) -> None:
        async_updates.append(update)

    req = AlgorithmRunRequest(
        run_id="custom-run-1",
        algorithm_id="peak_shave_v1",
        service_kind=ProviderServiceKind.OPTIMIZATION,
        parameters={"peak_limit_kw": 12.5},
        horizon_steps=4,
        baseline_id="base-1",
    )
    res = await runner.run(req, on_progress=record_progress)
    assert res.status == ProviderRunStatus.COMPLETED
    assert res.provider_id == "custom-peak-shaver"
    assert res.kpis == {"peak_kw": 12.5, "cost_eur": 41.2}
    assert res.baseline_deltas == {"peak_kw": -8.5, "cost_eur": -6.3}
    assert len(res.series["net_load_kw"]) == 4
    # Runner normalized mismatched progress identity to active run/provider
    assert all(u.run_id == "custom-run-1" for u in async_updates)
    assert all(u.provider_id == "custom-peak-shaver" for u in async_updates)
    assert async_updates[-1].status == ProviderRunStatus.COMPLETED
    assert async_updates[-1].progress_pct == 100.0

    # 2. Cooperative cancellation mid-run
    cancel_updates: list[AlgorithmProgressUpdate] = []
    cancel_token = CancellationToken()
    cancel_req = AlgorithmRunRequest(
        run_id="custom-run-cancel",
        provider_id="custom-peak-shaver",
        algorithm_id="peak_shave_v1",
        service_kind=ProviderServiceKind.OPTIMIZATION,
        parameters={"peak_limit_kw": 12.5, "cancel_after_step": 1},
    )
    cancel_res = await runner.run(
        cancel_req,
        on_progress=cancel_updates.append,
        cancel_token=cancel_token,
    )
    assert cancel_token.is_cancelled is True
    assert cancel_res.status == ProviderRunStatus.CANCELLED
    assert cancel_res.error == "User requested stop"
    assert cancel_updates[-1].status == ProviderRunStatus.CANCELLED

    # 3. ValueError from validate_request is wrapped as ProviderValidationError
    bad_req = AlgorithmRunRequest(
        run_id="custom-run-bad",
        provider_id="custom-peak-shaver",
        algorithm_id="peak_shave_v1",
        service_kind=ProviderServiceKind.OPTIMIZATION,
        parameters={"peak_limit_kw": -5},
    )
    with pytest.raises(ProviderValidationError, match="positive number"):
        await runner.run(bad_req)


async def test_registry_errors_and_runner_exception_and_cancellation_normalization() -> (
    None
):
    """Registry enforces uniqueness/protocol; runner normalizes failures & cancellations."""
    assert JobCancelledError is ProviderCancelledError

    registry = ProviderRegistry()
    sim_provider = _StubProvider(
        provider_id="sim-alpha",
        service_kind=ProviderServiceKind.SIMULATION,
        algorithm_id="sim_v1",
        kpis={"energy_kwh": 100.0},
    )
    registry.register(sim_provider)

    # Duplicate registration rejected unless replace=True
    with pytest.raises(ProviderRegistrationError, match="already registered"):
        registry.register(sim_provider)

    replacement = _StubProvider(
        provider_id="sim-alpha",
        service_kind=ProviderServiceKind.SIMULATION,
        algorithm_id="sim_v1",
        kpis={"energy_kwh": 200.0},
        fail_with=RuntimeError("solver diverged"),
    )
    registry.register(replacement, replace=True)

    # Non-conforming object rejected
    with pytest.raises(ProviderRegistrationError, match="AlgorithmProvider"):
        registry.register(object())  # type: ignore[arg-type]

    runner = ProviderRunner(registry)

    # Provider not found
    with pytest.raises(ProviderNotFoundError):
        await runner.run(
            AlgorithmRunRequest(
                run_id="missing-1",
                provider_id="does-not-exist",
                algorithm_id="sim_v1",
                service_kind=ProviderServiceKind.SIMULATION,
            )
        )

    with pytest.raises(ProviderNotFoundError):
        await runner.run(
            AlgorithmRunRequest(
                run_id="missing-2",
                algorithm_id="unknown_algo",
                service_kind=ProviderServiceKind.SIMULATION,
            )
        )

    # Contract validation failures: wrong service_kind, wrong algorithm_id, provider rejection
    with pytest.raises(ProviderValidationError, match="serves 'simulation'"):
        await runner.run(
            AlgorithmRunRequest(
                run_id="bad-kind",
                provider_id="sim-alpha",
                algorithm_id="sim_v1",
                service_kind=ProviderServiceKind.FORECASTING,
            )
        )

    with pytest.raises(ProviderValidationError, match="not advertised"):
        await runner.run(
            AlgorithmRunRequest(
                run_id="bad-algo",
                provider_id="sim-alpha",
                algorithm_id="nonexistent_algo",
                service_kind=ProviderServiceKind.SIMULATION,
            )
        )

    with pytest.raises(ProviderValidationError, match="reject_me"):
        await runner.run(
            AlgorithmRunRequest(
                run_id="bad-param",
                provider_id="sim-alpha",
                algorithm_id="sim_v1",
                service_kind=ProviderServiceKind.SIMULATION,
                parameters={"reject_me": True},
            )
        )

    # Unexpected exception normalized to status="failed" (never leaks traceback)
    fail_updates: list[AlgorithmProgressUpdate] = []
    fail_res = await runner.run(
        AlgorithmRunRequest(
            run_id="fail-1",
            provider_id="sim-alpha",
            algorithm_id="sim_v1",
            service_kind=ProviderServiceKind.SIMULATION,
        ),
        on_progress=fail_updates.append,
    )
    assert fail_res.status == ProviderRunStatus.FAILED
    assert fail_res.error == "RuntimeError: solver diverged"
    assert fail_res.started_at is not None
    assert fail_res.finished_at is not None
    assert fail_updates[-1].status == ProviderRunStatus.FAILED

    # Pre-cancelled token normalized to status="cancelled"
    pre_cancelled = CancellationToken()
    pre_cancelled.cancel("Aborted before start")
    cancel_res = await runner.run(
        AlgorithmRunRequest(
            run_id="cancel-pre",
            provider_id="sim-alpha",
            algorithm_id="sim_v1",
            service_kind=ProviderServiceKind.SIMULATION,
        ),
        cancel_token=pre_cancelled,
    )
    assert cancel_res.status == ProviderRunStatus.CANCELLED
    assert cancel_res.error == "Aborted before start"

    # Buggy provider returning non-AlgorithmRunResult is normalized to status="failed"
    class _BrokenResultProvider:
        def descriptor(self) -> ProviderDescriptor:
            return ProviderDescriptor(
                provider_id="broken-provider",
                name="Broken",
                service_kind=ProviderServiceKind.EXPLANATION,
                algorithms=["broken_algo"],
            )

        def validate_request(self, request: AlgorithmRunRequest) -> None:
            return None

        async def execute(
            self,
            request: AlgorithmRunRequest,
            on_progress: ProgressCallback,
            cancel_token: CancellationToken,
        ) -> Any:
            return {"not": "an AlgorithmRunResult"}

    registry.register(_BrokenResultProvider())
    broken_res = await runner.run(
        AlgorithmRunRequest(
            run_id="broken-1",
            provider_id="broken-provider",
            algorithm_id="broken_algo",
            service_kind=ProviderServiceKind.EXPLANATION,
        )
    )
    assert broken_res.status == ProviderRunStatus.FAILED
    assert broken_res.error is not None
    assert "expected AlgorithmRunResult" in broken_res.error

    # Unregister works and rejects double-unregister
    registry.unregister("broken-provider")
    with pytest.raises(ProviderNotFoundError):
        registry.unregister("broken-provider")

    # Buggy provider returning mismatched run_id is normalized to status="failed"
    class _MismatchedIdentityProvider:
        def descriptor(self) -> ProviderDescriptor:
            return ProviderDescriptor(
                provider_id="mismatched-provider",
                name="Mismatched",
                service_kind=ProviderServiceKind.EXPLANATION,
                algorithms=["mismatch_algo"],
            )

        def validate_request(self, request: AlgorithmRunRequest) -> None:
            return None

        async def execute(
            self,
            request: AlgorithmRunRequest,
            on_progress: ProgressCallback,
            cancel_token: CancellationToken,
        ) -> AlgorithmRunResult:
            return AlgorithmRunResult(
                run_id="different-run-id",
                provider_id="mismatched-provider",
                algorithm_id=request.algorithm_id,
                status=ProviderRunStatus.COMPLETED,
            )

    registry.register(_MismatchedIdentityProvider())
    mismatch_res = await runner.run(
        AlgorithmRunRequest(
            run_id="expected-run-id",
            provider_id="mismatched-provider",
            algorithm_id="mismatch_algo",
            service_kind=ProviderServiceKind.EXPLANATION,
        )
    )
    assert mismatch_res.status == ProviderRunStatus.FAILED
    assert mismatch_res.error is not None
    assert "mismatched run_id" in mismatch_res.error

    # LocalEngineProvider executes cleanly when bound with a local executor
    async def _local_exec(
        request: AlgorithmRunRequest,
        on_progress: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> AlgorithmRunResult:
        cancel_token.raise_if_cancelled()
        return AlgorithmRunResult(
            run_id=request.run_id,
            provider_id="bound-local-sim",
            algorithm_id=request.algorithm_id,
            status=ProviderRunStatus.COMPLETED,
            kpis={"ok": True},
        )

    bound_provider = LocalEngineProvider(
        ProviderDescriptor(
            provider_id="bound-local-sim",
            name="Bound Local Sim",
            service_kind=ProviderServiceKind.SIMULATION,
            algorithms=["energy_balance"],
        ),
        executor=_local_exec,
    )
    registry.register(bound_provider)
    bound_res = await runner.run(
        AlgorithmRunRequest(
            run_id="bound-1",
            algorithm_id="energy_balance",
            service_kind=ProviderServiceKind.SIMULATION,
        )
    )
    assert bound_res.status == ProviderRunStatus.COMPLETED
    assert bound_res.kpis == {"ok": True}
    assert [
        d.provider_id for d in registry.list_providers(ProviderServiceKind.SIMULATION)
    ] == ["bound-local-sim", "sim-alpha"]


def test_progress_and_result_schema_bounds() -> None:
    """Pydantic schemas reject out-of-range/non-finite progress and compute duration."""
    with pytest.raises(ValidationError):
        AlgorithmProgressUpdate(
            run_id="r1",
            provider_id="p1",
            status=ProviderRunStatus.RUNNING,
            progress_pct=105.0,
        )
    with pytest.raises(ValidationError):
        AlgorithmProgressUpdate(
            run_id="r1",
            provider_id="p1",
            status=ProviderRunStatus.RUNNING,
            progress_pct=float("nan"),
        )

    t0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 12, 0, 5, tzinfo=UTC)
    result = AlgorithmRunResult(
        run_id="r1",
        provider_id="p1",
        algorithm_id="a1",
        status=ProviderRunStatus.COMPLETED,
        started_at=t0,
        finished_at=t1,
    )
    assert result.duration_seconds == 5.0


async def test_default_provider_registry_reflects_local_engine_registry() -> None:
    """Default registry mirrors engine_registry metadata with strictly local providers."""
    registry = build_default_provider_registry()
    descriptors = registry.list_providers()
    provider_ids = {d.provider_id for d in descriptors}

    assert "ezcross-optimization" in provider_ids
    assert "ezcross-forecasting" in provider_ids

    expected_opt = {
        a.id for a in list_algorithms(engine_id="ezcross", service="optimisation")
    }
    expected_fcst = {
        a.id for a in list_algorithms(engine_id="ezcross", service="forecasting")
    }

    opt_provider = registry.get("ezcross-optimization")
    fcst_provider = registry.get("ezcross-forecasting")
    assert isinstance(opt_provider, LocalEngineProvider)
    assert isinstance(fcst_provider, LocalEngineProvider)
    assert set(opt_provider.descriptor().algorithms) == expected_opt
    assert set(fcst_provider.descriptor().algorithms) == expected_fcst
    assert opt_provider.descriptor().publishable_to_ioe is True

    # Running an unbound descriptor adapter through ProviderRunner normalizes to failed
    runner = ProviderRunner(registry)
    res = await runner.run(
        AlgorithmRunRequest(
            run_id="unbound-1",
            algorithm_id="milp",
            service_kind=ProviderServiceKind.OPTIMIZATION,
        )
    )
    assert res.status == ProviderRunStatus.FAILED
    assert res.error is not None
    assert "NotImplementedError" in res.error


async def test_get_engine_providers_endpoint_requires_auth_and_returns_descriptors(
    client: AsyncClient,
    auth_client: AsyncClient,
) -> None:
    """GET /api/v1/engines/providers enforces auth and delegates to ProviderRegistry."""
    unauth_resp = await client.get("/api/v1/engines/providers")
    assert unauth_resp.status_code in (401, 403)

    resp = await auth_client.get("/api/v1/engines/providers")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert isinstance(payload, list)
    assert len(payload) >= 2

    descriptors = [ProviderDescriptor.model_validate(item) for item in payload]
    expected_ids = {
        d.provider_id for d in get_default_provider_registry().list_providers()
    }
    assert {d.provider_id for d in descriptors} == expected_ids

    fcst_resp = await auth_client.get(
        "/api/v1/engines/providers", params={"service_kind": "forecasting"}
    )
    assert fcst_resp.status_code == 200, fcst_resp.text
    fcst_descriptors = [
        ProviderDescriptor.model_validate(item) for item in fcst_resp.json()
    ]
    assert len(fcst_descriptors) >= 1
    assert all(
        d.service_kind == ProviderServiceKind.FORECASTING for d in fcst_descriptors
    )

    invalid_resp = await auth_client.get(
        "/api/v1/engines/providers", params={"service_kind": "not_a_service"}
    )
    assert invalid_resp.status_code == 422
