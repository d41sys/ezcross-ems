"""Hardening and typing regression tests for CacheService and MLflowService."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError

# Ensure standalone execution under `pytest --noconftest` has required Settings env vars.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
)
os.environ.setdefault(
    "SECRET_KEY",
    "unit-test-secret-key-not-for-production-32bytes",
)

import app.services.cache_service as cache_mod
import app.services.mlflow_service as mlflow_mod
from app.services.cache_service import CacheService
from app.services.mlflow_service import (
    MLflowService,
    MLflowUnavailableError,
    _sanitize_uri_for_log,
    _validate_tracking_uri,
)

# ---------------------------------------------------------------------------
# Helpers / Fakes
# ---------------------------------------------------------------------------


class FakeAsyncRedis:
    """In-memory async Redis stub satisfying AsyncRedisClient."""

    def __init__(self) -> None:
        self.store: dict[str, tuple[int, str | bytes]] = {}
        self.ping_result: bool = True
        self.fail_on: dict[str, BaseException] = {}

    def _maybe_fail(self, op: str) -> None:
        exc = self.fail_on.get(op)
        if exc is not None:
            raise exc

    async def get(self, name: str) -> str | bytes | None:
        self._maybe_fail("get")
        entry = self.store.get(name)
        return entry[1] if entry is not None else None

    async def setex(self, name: str, time: int, value: str) -> object:
        self._maybe_fail("setex")
        self.store[name] = (time, value)
        return True

    async def scan_iter(self, match: str | None = None) -> AsyncIterator[str | bytes]:
        self._maybe_fail("scan_iter")
        import fnmatch

        keys = list(self.store.keys())
        for key in keys:
            if match is None or fnmatch.fnmatchcase(key, match):
                yield key

    async def delete(self, *names: str | bytes) -> int:
        self._maybe_fail("delete")
        removed = 0
        for name in names:
            key = name.decode("utf-8") if isinstance(name, bytes) else name
            if key in self.store:
                del self.store[key]
                removed += 1
        return removed

    async def ping(self) -> object:
        self._maybe_fail("ping")
        return self.ping_result


class FakeDataFrame:
    """Minimal pandas-DataFrame-like stub for MLflow search_runs tests."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    @property
    def empty(self) -> bool:
        return len(self._rows) == 0

    @property
    def iloc(self) -> list[dict[str, Any]]:
        return self._rows


def _build_mock_mlflow() -> MagicMock:
    """Create a mock mlflow module with working context manager and calls."""
    mock = MagicMock()
    mock.get_experiment_by_name.return_value = SimpleNamespace(experiment_id="42")
    mock.create_experiment.return_value = "99"

    def _start_run(**kwargs: Any) -> Any:
        if "run_id" in kwargs:
            return nullcontext()
        return SimpleNamespace(info=SimpleNamespace(run_id="run-abc-123"))

    mock.start_run.side_effect = _start_run
    mock.get_artifact_uri.return_value = "runs:/run-abc-123/model"
    mock.register_model.return_value = SimpleNamespace(version="7")
    return mock


# ===========================================================================
# Static Hygiene Regression Tests
# ===========================================================================


def test_no_type_ignore_in_cache_and_mlflow_services() -> None:
    """Both service modules must carry zero `# type: ignore` suppressions."""
    services_dir = Path(cache_mod.__file__).parent
    for filename in ("cache_service.py", "mlflow_service.py"):
        content = (services_dir / filename).read_text(encoding="utf-8")
        assert "type: ignore" not in content, f"Found type: ignore in {filename}"


# ===========================================================================
# CacheService Tests
# ===========================================================================


class TestCacheServiceNormalPaths:
    """Happy-path tests for CacheService."""

    def test_compute_state_hash_is_deterministic(self) -> None:
        h1 = CacheService.compute_state_hash(
            {"b": 2, "a": 1, "nested": {"y": 0, "x": 1}}
        )
        h2 = CacheService.compute_state_hash(
            {"nested": {"x": 1, "y": 0}, "a": 1, "b": 2}
        )
        assert h1 == h2
        assert len(h1) == 64
        assert all(c in "0123456789abcdef" for c in h1)

    @pytest.mark.asyncio
    async def test_shap_explanation_round_trip_and_miss(self) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        svc.redis = fake

        assert await svc.get_shap_explanation("abc123def456") is None

        payload = {
            "feature_values": [1.0, 2.0],
            "shap_values": [0.2, -0.1],
            "base_value": 0.5,
        }
        await svc.set_shap_explanation("abc123def456", payload)
        assert fake.store["shap:abc123def456"][0] == 86400
        assert await svc.get_shap_explanation("abc123def456") == payload

    @pytest.mark.asyncio
    async def test_get_handles_bytes_payload(self) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        fake.store["shap:byteshash"] = (60, b'{"base_value": 1.25}')
        svc.redis = fake

        assert await svc.get_shap_explanation("byteshash") == {"base_value": 1.25}

    @pytest.mark.asyncio
    async def test_counterfactual_and_recommendation_round_trips(self) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        svc.redis = fake

        await svc.set_counterfactual(
            42, "param_hash_1", {"delta_cost": -12.5}, ttl_seconds=120
        )
        assert fake.store["counterfactual:42:param_hash_1"][0] == 120
        assert await svc.get_counterfactual(42, "param_hash_1") == {"delta_cost": -12.5}
        assert await svc.get_counterfactual(42, "missing_hash") is None

        await svc.set_algorithm_recommendation(7, "prio-v1.0", {"algo": "SAC"})
        assert fake.store["recommendation:7:prio-v1.0"][0] == 3600
        assert await svc.get_algorithm_recommendation(7, "prio-v1.0") == {"algo": "SAC"}
        assert await svc.get_algorithm_recommendation(7, "other") is None

    @pytest.mark.asyncio
    async def test_invalidate_simulation_cache_only_removes_target_simulation(
        self,
    ) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        svc.redis = fake

        await svc.set_counterfactual(10, "p1", {"v": 1})
        await svc.set_counterfactual(10, "p2", {"v": 2})
        await svc.set_counterfactual(100, "p1", {"v": 3})
        await svc.set_shap_explanation("h10", {"v": 4})

        await svc.invalidate_simulation_cache(10)

        assert "counterfactual:10:p1" not in fake.store
        assert "counterfactual:10:p2" not in fake.store
        assert "counterfactual:100:p1" in fake.store
        assert "shap:h10" in fake.store

    @pytest.mark.asyncio
    async def test_invalidate_prefix_deletes_matching_keys(self) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        svc.redis = fake

        await svc.set_shap_explanation("a1", {"v": 1})
        await svc.set_shap_explanation("a2", {"v": 2})
        await svc.set_counterfactual(5, "p1", {"v": 3})

        deleted = await svc.invalidate_prefix("shap:")
        assert deleted == 2
        assert "shap:a1" not in fake.store
        assert "shap:a2" not in fake.store
        assert "counterfactual:5:p1" in fake.store

    @pytest.mark.asyncio
    async def test_health_check_and_disconnect(self) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        pool = MagicMock()
        pool.disconnect = AsyncMock()
        svc.redis = fake
        svc._pool = pool

        assert await svc.health_check() is True
        fake.ping_result = False
        assert await svc.health_check() is False

        await svc.disconnect()
        pool.disconnect.assert_awaited_once()
        assert svc.redis is None
        assert svc._pool is None

    @pytest.mark.asyncio
    async def test_connect_initializes_pool_and_client_lazily(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_pool = MagicMock()
        fake_pool.disconnect = AsyncMock()
        fake_client = FakeAsyncRedis()

        from_url_mock = MagicMock(return_value=fake_pool)
        redis_cls_mock = MagicMock(return_value=fake_client)
        monkeypatch.setattr(cache_mod.redis.ConnectionPool, "from_url", from_url_mock)
        monkeypatch.setattr(cache_mod.redis, "Redis", redis_cls_mock)

        svc = CacheService()
        assert svc.redis is None
        assert await svc.health_check() is True
        from_url_mock.assert_called_once()
        redis_cls_mock.assert_called_once_with(connection_pool=fake_pool)
        assert svc.redis is fake_client

        # Second connect is a no-op
        await svc.connect()
        from_url_mock.assert_called_once()

        await svc.disconnect()
        fake_pool.disconnect.assert_awaited_once()
        assert svc.redis is None


class TestCacheServiceAdversarialPaths:
    """Validation, serialization, and error-boundary tests for CacheService."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_key",
        [
            "",
            "   ",
            "abc\r\nFLUSHALL",
            "abc\ndef",
            "abc\x00def",
            "abc\tdef",
            "abc def",
            "abc:def",
            "abc*",
            "abc?",
            "abc[0]",
            "abc\\def",
            "a" * 257,
            "\u200b",  # zero-width format control char
        ],
    )
    async def test_rejects_unsafe_key_segments(self, bad_key: str) -> None:
        svc = CacheService()
        svc.redis = FakeAsyncRedis()

        with pytest.raises(ValueError):
            await svc.get_shap_explanation(bad_key)
        with pytest.raises(ValueError):
            await svc.set_shap_explanation(bad_key, {"ok": 1})
        with pytest.raises(ValueError):
            await svc.get_counterfactual(1, bad_key)
        with pytest.raises(ValueError):
            await svc.set_counterfactual(1, bad_key, {"ok": 1})
        with pytest.raises(ValueError):
            await svc.get_algorithm_recommendation(1, bad_key)
        with pytest.raises(ValueError):
            await svc.set_algorithm_recommendation(1, bad_key, {"ok": 1})

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_prefix",
        [
            "",
            "   ",
            ":",
            ":::",
            "shap:*",
            "shap:?",
            "shap:[a-z]",
            "shap:\\x",
            "shap:\r\nSET x 1",
            "shap: has space",
            "shap:\x00",
            "p" * 257,
        ],
    )
    async def test_invalidate_prefix_rejects_unsafe_prefixes_and_globs(
        self, bad_prefix: str
    ) -> None:
        svc = CacheService()
        svc.redis = FakeAsyncRedis()

        with pytest.raises(ValueError):
            await svc.invalidate_prefix(bad_prefix)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_id", [0, -1, -999, True, False, 1.5, "1", "*"])
    async def test_rejects_invalid_entity_ids(self, bad_id: Any) -> None:
        svc = CacheService()
        svc.redis = FakeAsyncRedis()

        with pytest.raises(ValueError):
            await svc.get_counterfactual(bad_id, "validhash")
        with pytest.raises(ValueError):
            await svc.set_counterfactual(bad_id, "validhash", {"a": 1})
        with pytest.raises(ValueError):
            await svc.invalidate_simulation_cache(bad_id)
        with pytest.raises(ValueError):
            await svc.get_algorithm_recommendation(bad_id, "validhash")
        with pytest.raises(ValueError):
            await svc.set_algorithm_recommendation(bad_id, "validhash", {"a": 1})

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_ttl",
        [
            0,
            -1,
            -86400,
            True,
            False,
            float("nan"),
            float("inf"),
            float("-inf"),
            1.5,
            "60",
            2_147_483_648,
        ],
    )
    async def test_rejects_invalid_ttls(self, bad_ttl: Any) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        svc.redis = fake

        with pytest.raises(ValueError):
            await svc.set_shap_explanation("validhash", {"x": 1}, ttl_seconds=bad_ttl)
        with pytest.raises(ValueError):
            await svc.set_counterfactual(1, "validhash", {"x": 1}, ttl_seconds=bad_ttl)
        with pytest.raises(ValueError):
            await svc.set_algorithm_recommendation(
                1, "validhash", {"x": 1}, ttl_seconds=bad_ttl
            )
        assert fake.store == {}

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_payload",
        [
            {"v": float("nan")},
            {"v": float("inf")},
            {"v": float("-inf")},
            {"nested": {"vals": [1.0, float("nan")]}},
            {"nested": [float("inf")]},
        ],
    )
    async def test_rejects_nan_and_inf_in_json_serialization(
        self, bad_payload: dict[str, Any]
    ) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        svc.redis = fake

        with pytest.raises(ValueError):
            CacheService.compute_state_hash(bad_payload)
        with pytest.raises(ValueError):
            await svc.set_shap_explanation("validhash", bad_payload)
        with pytest.raises(ValueError):
            await svc.set_counterfactual(1, "validhash", bad_payload)
        with pytest.raises(ValueError):
            await svc.set_algorithm_recommendation(1, "validhash", bad_payload)
        assert fake.store == {}

    @pytest.mark.asyncio
    async def test_rejects_non_dict_payloads(self) -> None:
        svc = CacheService()
        svc.redis = FakeAsyncRedis()

        with pytest.raises(ValueError):
            CacheService.compute_state_hash(["not", "a", "dict"])  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            await svc.set_shap_explanation("validhash", "not-a-dict")  # type: ignore[arg-type]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "corrupt_raw",
        [
            "{not valid json",
            '{"v": NaN}',
            '{"v": Infinity}',
            '{"v": -Infinity}',
            "[1, 2, 3]",
            '"just a string"',
            b"\xff\xfe\x00invalid-utf8",
        ],
    )
    async def test_corrupt_or_non_finite_cached_payload_returns_none(
        self, corrupt_raw: str | bytes
    ) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        fake.store["shap:corrupt"] = (60, corrupt_raw)
        svc.redis = fake

        assert await svc.get_shap_explanation("corrupt") is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "err",
        [RedisConnectionError("connection refused"), OSError("network down")],
    )
    async def test_targeted_redis_and_os_error_handling(self, err: Exception) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        fake.fail_on = {
            "get": err,
            "setex": err,
            "scan_iter": err,
            "ping": err,
        }
        svc.redis = fake

        assert await svc.get_shap_explanation("validhash") is None
        await svc.set_shap_explanation("validhash", {"ok": 1})
        await svc.invalidate_simulation_cache(1)
        assert await svc.invalidate_prefix("shap:") == 0
        assert await svc.health_check() is False

    @pytest.mark.asyncio
    async def test_disconnect_handles_redis_error_and_clears_state(self) -> None:
        svc = CacheService()
        pool = MagicMock()
        pool.disconnect = AsyncMock(side_effect=RedisError("pool close failed"))
        svc.redis = FakeAsyncRedis()
        svc._pool = pool

        await svc.disconnect()
        assert svc.redis is None
        assert svc._pool is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "base_exc_cls", [asyncio.CancelledError, KeyboardInterrupt]
    )
    async def test_base_exceptions_are_never_swallowed(
        self, base_exc_cls: type[BaseException]
    ) -> None:
        svc = CacheService()
        fake = FakeAsyncRedis()
        fake.fail_on = {
            "get": base_exc_cls(),
            "setex": base_exc_cls(),
            "scan_iter": base_exc_cls(),
            "ping": base_exc_cls(),
        }
        svc.redis = fake

        with pytest.raises(base_exc_cls):
            await svc.get_shap_explanation("validhash")
        with pytest.raises(base_exc_cls):
            await svc.set_shap_explanation("validhash", {"ok": 1})
        with pytest.raises(base_exc_cls):
            await svc.invalidate_simulation_cache(1)
        with pytest.raises(base_exc_cls):
            await svc.invalidate_prefix("shap:")
        with pytest.raises(base_exc_cls):
            await svc.health_check()


# ===========================================================================
# MLflowService Tests
# ===========================================================================


class TestMLflowTrackingUriAndSecrets:
    """Tracking URI scheme validation and log-secret redaction tests."""

    @pytest.mark.parametrize(
        "valid_uri",
        [
            "file:./mlruns",
            "file:///tmp/mlruns",
            "file://localhost/tmp/mlruns",
            "http://localhost:5000",
            "https://mlflow.example.com:8443/tracking",
            "https://[::1]:5000/api",
            "./mlruns",
            "mlruns",
            "data/mlruns",
        ],
    )
    def test_valid_tracking_uris_accepted(self, valid_uri: str) -> None:
        assert _validate_tracking_uri(valid_uri) == valid_uri

    @pytest.mark.parametrize(
        "invalid_uri",
        [
            "",
            "   ",
            " http://localhost:5000 ",
            "http://localhost:5000\r\nX-Inject: 1",
            "http://localhost:5000\x00",
            "http://",
            "https://",
            "http://localhost:notaport",
            "ftp://example.com/mlruns",
            "sqlite:///tmp/mlflow.db",
            "postgresql://user:pass@host/db",
            "javascript:alert(1)",
            "databricks://workspace",
            "file://evil.example.com/share",
            "file:///tmp/../etc/passwd",
            "file:../outside",
            "file:%2e%2e/outside",
            "file:",
            "../mlruns",
            "nested/../../escape",
            "/etc/mlruns",
            "//evil.example.com/mlruns",
            "C:mlruns",
            "mlruns?token=abc",
        ],
    )
    def test_invalid_tracking_uris_rejected(self, invalid_uri: str) -> None:
        with pytest.raises(ValueError):
            _validate_tracking_uri(invalid_uri)

    def test_sanitize_uri_strips_credentials_query_and_fragment(self) -> None:
        raw = "https://alice:s3cr3t-pass@mlflow.example.com:5000/api?token=tok_999#frag"
        sanitized = _sanitize_uri_for_log(raw)
        assert sanitized == "https://mlflow.example.com:5000/api"
        assert "alice" not in sanitized
        assert "s3cr3t-pass" not in sanitized
        assert "tok_999" not in sanitized
        assert "frag" not in sanitized

    def test_init_and_error_logs_never_leak_secrets(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        secret_uri = (
            "https://deploy_user:ULTRA_SECRET_PW@mlflow.internal:5000/v1"
            "?api_key=SECRET_TOKEN_XYZ#section"
        )
        monkeypatch.setattr(
            mlflow_mod, "settings", SimpleNamespace(MLFLOW_TRACKING_URI=secret_uri)
        )

        mock_mlflow = _build_mock_mlflow()
        mock_mlflow.register_model.side_effect = mlflow_mod.MlflowException(
            "401 Unauthorized for https://deploy_user:ULTRA_SECRET_PW@mlflow.internal?api_key=SECRET_TOKEN_XYZ"
        )
        monkeypatch.setattr(mlflow_mod, "mlflow", mock_mlflow)
        monkeypatch.setattr(
            mlflow_mod, "MlflowClient", MagicMock(return_value=MagicMock())
        )

        with caplog.at_level(logging.DEBUG, logger=mlflow_mod.__name__):
            svc = MLflowService()
            with pytest.raises(mlflow_mod.MlflowException):
                svc.register_model("run-1", "sac_policy", "models/sac.zip")

        combined_logs = "\n".join(record.getMessage() for record in caplog.records)
        assert "https://mlflow.internal:5000/v1" in combined_logs
        assert "ULTRA_SECRET_PW" not in combined_logs
        assert "SECRET_TOKEN_XYZ" not in combined_logs
        assert "deploy_user" not in combined_logs

    def test_init_rejects_disallowed_scheme(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            mlflow_mod,
            "settings",
            SimpleNamespace(MLFLOW_TRACKING_URI="ftp://evil.com/mlruns"),
        )
        with pytest.raises(ValueError, match="Unsupported MLflow tracking URI scheme"):
            MLflowService()


class TestMLflowServiceNormalPaths:
    """Happy-path tests for MLflowService using a mocked MLflow backend."""

    def _make_service(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[MLflowService, MagicMock]:
        monkeypatch.setattr(
            mlflow_mod,
            "settings",
            SimpleNamespace(MLFLOW_TRACKING_URI="https://mlflow.local:5000"),
        )
        mock_mlflow = _build_mock_mlflow()
        monkeypatch.setattr(mlflow_mod, "mlflow", mock_mlflow)
        monkeypatch.setattr(
            mlflow_mod, "MlflowClient", MagicMock(return_value=MagicMock())
        )
        svc = MLflowService()
        assert svc.is_available is True
        return svc, mock_mlflow

    def test_start_run_existing_new_and_default_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        svc, mock_mlflow = self._make_service(monkeypatch)

        # Existing experiment
        run_id = svc.start_run("sac_exp", run_name="run_1", tags={"env": "lab"})
        assert run_id == "run-abc-123"
        mock_mlflow.start_run.assert_called_with(
            experiment_id="42", run_name="run_1", tags={"env": "lab"}
        )

        # Missing experiment -> create
        mock_mlflow.get_experiment_by_name.return_value = None
        svc.start_run("new_exp")
        mock_mlflow.create_experiment.assert_called_once_with("new_exp")
        mock_mlflow.start_run.assert_called_with(
            experiment_id="99", run_name=None, tags=None
        )

        # MlflowException on lookup -> fallback to "0"
        mock_mlflow.get_experiment_by_name.side_effect = mlflow_mod.MlflowException(
            "offline"
        )
        svc.start_run("flaky_exp")
        mock_mlflow.start_run.assert_called_with(
            experiment_id="0", run_name=None, tags=None
        )

    def test_log_params_metrics_artifact_end_and_register(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        svc, mock_mlflow = self._make_service(monkeypatch)

        with caplog.at_level(logging.DEBUG, logger=mlflow_mod.__name__):
            svc.log_params(
                "run-1",
                {
                    "learning_rate": 3e-4,
                    "batch_size": 64,
                    "use_sde": True,
                    "algo": "sac",
                    "optional": None,
                    "secret_token": "DO_NOT_LOG_THIS_VALUE",
                },
            )
        combined = "\n".join(r.getMessage() for r in caplog.records)
        assert "DO_NOT_LOG_THIS_VALUE" not in combined
        assert mock_mlflow.log_param.call_count == 6

        svc.log_metrics("run-1", {"episode_reward": 123.4, "episodes": 10}, step=0)
        mock_mlflow.log_metric.assert_any_call("episode_reward", 123.4, step=0)
        mock_mlflow.log_metric.assert_any_call("episodes", 10.0, step=0)

        svc.log_artifact(
            "run-1", Path("artifacts/model.zip"), artifact_path="checkpoints"
        )
        mock_mlflow.log_artifact.assert_called_with(
            "artifacts/model.zip", "checkpoints"
        )

        svc.end_run("run-1", status="FINISHED")
        mock_mlflow.end_run.assert_called_with(status="FINISHED")

        version = svc.register_model("run-1", "sac_policy", "artifacts/model.zip")
        assert version == "7"

    def test_get_best_run_variants(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc, mock_mlflow = self._make_service(monkeypatch)

        mock_mlflow.search_runs.return_value = FakeDataFrame(
            [
                {
                    "run_id": "best-1",
                    "metrics.episode_reward_mean": 99.5,
                    "metrics.metrics.nested": 1.0,
                    "params.lr": "0.0003",
                    "status": "FINISHED",
                }
            ]
        )
        best = svc.get_best_run("sac_exp", metric="episode_reward_mean", order="DESC")
        assert best == {
            "run_id": "best-1",
            "metrics": {"episode_reward_mean": 99.5, "metrics.nested": 1.0},
            "params": {"lr": "0.0003"},
        }

        # Empty DataFrame
        mock_mlflow.search_runs.return_value = FakeDataFrame([])
        assert svc.get_best_run("sac_exp") is None

        # Unexpected list return
        mock_mlflow.search_runs.return_value = [{"run_id": "x"}]
        assert svc.get_best_run("sac_exp") is None

        # Missing experiment
        mock_mlflow.get_experiment_by_name.return_value = None
        assert svc.get_best_run("unknown_exp") is None


class TestMLflowServiceAdversarialAndUnavailablePaths:
    """Validation, unavailable/uninstalled handling, and BaseException tests."""

    def _make_service(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[MLflowService, MagicMock]:
        monkeypatch.setattr(
            mlflow_mod,
            "settings",
            SimpleNamespace(MLFLOW_TRACKING_URI="https://mlflow.local:5000"),
        )
        mock_mlflow = _build_mock_mlflow()
        monkeypatch.setattr(mlflow_mod, "mlflow", mock_mlflow)
        monkeypatch.setattr(
            mlflow_mod, "MlflowClient", MagicMock(return_value=MagicMock())
        )
        return MLflowService(), mock_mlflow

    @pytest.mark.parametrize(
        "bad_value",
        [
            float("nan"),
            float("inf"),
            float("-inf"),
            True,
            False,
            "1.5",
            None,
            [1.0],
        ],
    )
    def test_log_metrics_rejects_non_finite_and_bool_atomically(
        self, monkeypatch: pytest.MonkeyPatch, bad_value: Any
    ) -> None:
        svc, mock_mlflow = self._make_service(monkeypatch)

        with pytest.raises(ValueError):
            svc.log_metrics("run-1", {"good": 1.0, "bad": bad_value}, step=1)
        mock_mlflow.start_run.assert_not_called()
        mock_mlflow.log_metric.assert_not_called()

    @pytest.mark.parametrize("bad_step", [-1, True, False, 1.5, "1"])
    def test_log_metrics_rejects_invalid_step(
        self, monkeypatch: pytest.MonkeyPatch, bad_step: Any
    ) -> None:
        svc, mock_mlflow = self._make_service(monkeypatch)

        with pytest.raises(ValueError):
            svc.log_metrics("run-1", {"loss": 0.1}, step=bad_step)
        mock_mlflow.start_run.assert_not_called()

    @pytest.mark.parametrize(
        "bad_params",
        [
            {"lr": float("nan")},
            {"lr": float("inf")},
            {"lr": float("-inf")},
            {"nested": [1.0, float("nan")]},
            {"nested": {"inner": float("-inf")}},
            {"complex_val": 1 + 2j},
            {"bad_str": "hello\r\nworld"},
            {"bad\nkey": "ok"},
            {"": "ok"},
        ],
    )
    def test_log_params_rejects_non_finite_and_control_chars_atomically(
        self, monkeypatch: pytest.MonkeyPatch, bad_params: dict[str, Any]
    ) -> None:
        svc, mock_mlflow = self._make_service(monkeypatch)

        with pytest.raises(ValueError):
            svc.log_params("run-1", bad_params)
        mock_mlflow.start_run.assert_not_called()
        mock_mlflow.log_param.assert_not_called()

    def test_rejects_invalid_status_order_metric_and_paths(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        svc, mock_mlflow = self._make_service(monkeypatch)

        with pytest.raises(ValueError):
            svc.end_run("run-1", status="RUNNING")
        with pytest.raises(ValueError):
            svc.get_best_run("exp", order="SIDEWAYS")
        with pytest.raises(ValueError):
            svc.get_best_run("exp", metric="loss DESC; DROP TABLE runs")
        with pytest.raises(ValueError):
            svc.log_artifact("run-1", "model.zip", artifact_path="../escape")
        with pytest.raises(ValueError):
            svc.log_artifact("run-1", "model.zip", artifact_path="/abs/path")
        with pytest.raises(ValueError):
            svc.start_run("bad\nexp")
        with pytest.raises(ValueError):
            svc.start_run("ok_exp", tags={"bad key": "v"})
        with pytest.raises(ValueError):
            svc.start_run("ok_exp", tags={"ok": "bad\nval"})

        mock_mlflow.start_run.assert_not_called()

    def test_uninstalled_mlflow_degrades_gracefully(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            mlflow_mod,
            "settings",
            SimpleNamespace(MLFLOW_TRACKING_URI="file:./mlruns"),
        )
        monkeypatch.setattr(mlflow_mod, "mlflow", None)
        monkeypatch.setattr(mlflow_mod, "MlflowClient", None)

        svc = MLflowService()
        assert svc.is_available is False
        assert svc.client is None

        # Validation still runs before unavailability error
        with pytest.raises(ValueError):
            svc.log_metrics("run-1", {"loss": float("nan")})

        with pytest.raises(MLflowUnavailableError):
            svc.start_run("exp")
        with pytest.raises(MLflowUnavailableError):
            svc.log_params("run-1", {"lr": 0.01})
        with pytest.raises(MLflowUnavailableError):
            svc.log_metrics("run-1", {"loss": 0.1})
        with pytest.raises(MLflowUnavailableError):
            svc.log_artifact("run-1", "model.zip")
        with pytest.raises(MLflowUnavailableError):
            svc.end_run("run-1")
        with pytest.raises(MLflowUnavailableError):
            svc.register_model("run-1", "policy", "model.zip")
        assert svc.get_best_run("exp") is None

    def test_init_and_runtime_backend_errors_handled_cleanly(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            mlflow_mod,
            "settings",
            SimpleNamespace(MLFLOW_TRACKING_URI="https://mlflow.local:5000"),
        )
        mock_mlflow = _build_mock_mlflow()
        monkeypatch.setattr(mlflow_mod, "mlflow", mock_mlflow)
        monkeypatch.setattr(
            mlflow_mod,
            "MlflowClient",
            MagicMock(side_effect=mlflow_mod.MlflowException("backend down")),
        )

        # __init__ degrades cleanly instead of crashing import/startup
        unavailable_svc = MLflowService()
        assert unavailable_svc.is_available is False
        assert unavailable_svc.get_best_run("exp") is None
        with pytest.raises(MLflowUnavailableError):
            unavailable_svc.start_run("exp")

        # Runtime backend failures raise MLflowUnavailableError (or None for get_best_run)
        monkeypatch.setattr(
            mlflow_mod, "MlflowClient", MagicMock(return_value=MagicMock())
        )
        svc = MLflowService()
        mock_mlflow.start_run.side_effect = OSError("connection reset")

        with pytest.raises(MLflowUnavailableError):
            svc.start_run("exp")
        with pytest.raises(MLflowUnavailableError):
            svc.log_params("run-1", {"a": 1})
        with pytest.raises(MLflowUnavailableError):
            svc.log_metrics("run-1", {"loss": 0.2})
        with pytest.raises(MLflowUnavailableError):
            svc.log_artifact("run-1", "a.zip")
        with pytest.raises(MLflowUnavailableError):
            svc.end_run("run-1")

        mock_mlflow.search_runs.side_effect = OSError("timeout")
        assert svc.get_best_run("exp") is None

    def test_base_exception_never_swallowed_in_mlflow_service(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        svc, mock_mlflow = self._make_service(monkeypatch)

        mock_mlflow.get_experiment_by_name.side_effect = KeyboardInterrupt()
        with pytest.raises(KeyboardInterrupt):
            svc.start_run("exp")
        with pytest.raises(KeyboardInterrupt):
            svc.get_best_run("exp")
