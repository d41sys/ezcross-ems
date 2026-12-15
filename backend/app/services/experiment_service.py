"""Experiment service helpers: ownership checks, CSV sanitization, and model comparisons."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Literal, TypedDict

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.building import get_buildings_by_ids
from app.repositories.environment import get_environment
from app.repositories.experiment_repository import get_experiment
from app.repositories.lec import get_lec

ModelStatus = Literal["available", "unavailable"]

MAX_IDENTIFIER_LENGTH = 128
MAX_SMAPE = 200.0
MAX_R2 = 1.0
_RMSE_MAE_TOLERANCE = 1e-9
_VALID_STATUSES = frozenset({"available", "unavailable"})
_CSV_ALWAYS_FORMULA_PREFIXES = ("=", "@", "\t", "\r")
_CSV_SIGNED_PREFIXES = ("+", "-")


def _is_plain_finite_number(text: str) -> bool:
    if "_" in text:
        return False
    try:
        return math.isfinite(float(text))
    except ValueError:
        return False


def sanitize_csv_cell(value: Any) -> Any:
    """Neutralize CSV formula injection (OWASP CWE-1236) on string cells.

    Prefixes string values starting with ``=``, ``@``, ``+``, ``-``, ``\\t``, or
    ``\\r`` (including after leading ASCII whitespace) with a single quote ``'``.
    Numeric primitives (``int``, ``float``, ``bool``) and plain finite signed
    numeric strings (such as ``"-12.5"``) are preserved untouched.
    """
    if not isinstance(value, str) or not value:
        return value
    if value[0] in _CSV_ALWAYS_FORMULA_PREFIXES:
        return f"'{value}"
    stripped = value.lstrip(" \t\r\n\x00\x0b\x0c")
    if not stripped:
        return value
    if stripped[0] in _CSV_ALWAYS_FORMULA_PREFIXES:
        return f"'{value}"
    if stripped[0] in _CSV_SIGNED_PREFIXES and not _is_plain_finite_number(stripped):
        return f"'{value}"
    return value


async def validate_experiment_references(
    db: AsyncSession,
    *,
    user_id: int,
    environment_id: int | None,
    optimization_scope: str | None,
    building_ids: Sequence[int] | None,
    lec_id: int | None,
    forecast_source_experiment_id: int | None,
) -> None:
    """Verify tenant ownership of every entity referenced by an experiment.

    Raises uniform HTTP 404 errors whether a referenced record does not exist
    or belongs to another tenant, preventing cross-tenant existence oracles.
    """
    if environment_id is not None:
        env = await get_environment(db, environment_id)
        if env is None or env.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )

    if building_ids and (
        optimization_scope == "building" or optimization_scope is None
    ):
        unique_ids = list(dict.fromkeys(building_ids))
        if environment_id is not None:
            found = await get_buildings_by_ids(
                db, unique_ids, environment_id=environment_id
            )
            if len(found) != len(unique_ids):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Building not found",
                )
        else:
            found = await get_buildings_by_ids(db, unique_ids)
            if len(found) != len(unique_ids):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Building not found",
                )
            for b_env_id in {b.environment_id for b in found}:
                b_env = await get_environment(db, b_env_id)
                if b_env is None or b_env.user_id != user_id:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Building not found",
                    )

    if lec_id is not None and (
        optimization_scope == "lec" or optimization_scope is None
    ):
        if environment_id is not None:
            lec = await get_lec(db, lec_id, environment_id=environment_id)
            if lec is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="LEC not found",
                )
        else:
            lec = await get_lec(db, lec_id)
            if lec is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="LEC not found",
                )
            lec_env = await get_environment(db, lec.environment_id)
            if lec_env is None or lec_env.user_id != user_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="LEC not found",
                )

    if forecast_source_experiment_id is not None:
        src_exp = await get_experiment(db, forecast_source_experiment_id)
        if src_exp is None or src_exp.created_by != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Forecast source experiment not found",
            )


class ModelComparisonEntry(TypedDict):
    id: str
    name: str
    status: ModelStatus
    metrics_available: bool
    smape: float | None
    mae: float | None
    rmse: float | None
    r2: float | None


class ModelComparisonPayload(TypedDict):
    models: list[dict[str, Any]]
    best_model: str | None
    dataset: str


def _validate_label(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a non-empty string")
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"{field_name} must not contain control characters")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string")
    if len(cleaned) > MAX_IDENTIFIER_LENGTH:
        raise ValueError(
            f"{field_name} must not exceed {MAX_IDENTIFIER_LENGTH} characters"
        )
    return cleaned


def validate_metric_value(
    metric_name: str,
    value: object,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float | None:
    """Validate an optional benchmark metric for finiteness and domain bounds."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{metric_name} must be a finite number or None")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{metric_name} must be finite")
    if min_value is not None and numeric < min_value:
        raise ValueError(f"{metric_name} must be >= {min_value}")
    if max_value is not None and numeric > max_value:
        raise ValueError(f"{metric_name} must be <= {max_value}")
    return numeric


def build_model_comparison_entry(
    *,
    model_id: str,
    name: str,
    status: ModelStatus = "available",
    smape: float | None = None,
    mae: float | None = None,
    rmse: float | None = None,
    r2: float | None = None,
) -> ModelComparisonEntry:
    """Build and validate a single model comparison entry."""
    validated_id = _validate_label(model_id, "model_id")
    validated_name = _validate_label(name, "name")
    if status not in _VALID_STATUSES:
        raise ValueError(f"status must be one of {sorted(_VALID_STATUSES)}")

    validated_smape = validate_metric_value(
        "smape", smape, min_value=0.0, max_value=MAX_SMAPE
    )
    validated_mae = validate_metric_value("mae", mae, min_value=0.0)
    validated_rmse = validate_metric_value("rmse", rmse, min_value=0.0)
    validated_r2 = validate_metric_value("r2", r2, max_value=MAX_R2)

    if (
        validated_mae is not None
        and validated_rmse is not None
        and validated_rmse + _RMSE_MAE_TOLERANCE < validated_mae
    ):
        raise ValueError("rmse cannot be smaller than mae")

    metrics_available = any(
        metric is not None
        for metric in (validated_smape, validated_mae, validated_rmse, validated_r2)
    )
    return {
        "id": validated_id,
        "name": validated_name,
        "status": status,
        "metrics_available": metrics_available,
        "smape": validated_smape,
        "mae": validated_mae,
        "rmse": validated_rmse,
        "r2": validated_r2,
    }


def _select_best_model(entries: Sequence[ModelComparisonEntry]) -> str | None:
    available = [entry for entry in entries if entry["status"] == "available"]
    with_smape = [
        (entry["smape"], entry["id"])
        for entry in available
        if entry["smape"] is not None
    ]
    if with_smape:
        return min(with_smape, key=lambda pair: (pair[0], pair[1]))[1]
    with_rmse = [
        (entry["rmse"], entry["id"]) for entry in available if entry["rmse"] is not None
    ]
    if with_rmse:
        return min(with_rmse, key=lambda pair: (pair[0], pair[1]))[1]
    return None


def build_model_comparison_payload(
    *,
    measured_models: Sequence[Mapping[str, Any]] | None = None,
    dataset: str = "available_trained_models",
) -> ModelComparisonPayload:
    """Return honest model availability for the comparison endpoint.

    The endpoint previously mixed a real TiDE entry with placeholder GRU/LSTM/
    XGBoost metrics. Until measured benchmark results exist, only expose the
    available trained model and mark metrics as unavailable instead of making up
    evidence.
    """
    validated_dataset = _validate_label(dataset, "dataset")

    if measured_models is None:
        entries: list[ModelComparisonEntry] = [
            build_model_comparison_entry(
                model_id="tide",
                name="TiDE",
                status="available",
            )
        ]
    else:
        entries = []
        seen_ids: set[str] = set()
        for raw_entry in measured_models:
            if not isinstance(raw_entry, Mapping):
                raise ValueError("each measured model entry must be a mapping")
            raw_status = raw_entry.get("status", "available")
            if raw_status not in _VALID_STATUSES:
                raise ValueError(f"status must be one of {sorted(_VALID_STATUSES)}")
            status_literal: ModelStatus = (
                "available" if raw_status == "available" else "unavailable"
            )
            entry = build_model_comparison_entry(
                model_id=raw_entry.get("id", ""),
                name=raw_entry.get("name", ""),
                status=status_literal,
                smape=raw_entry.get("smape"),
                mae=raw_entry.get("mae"),
                rmse=raw_entry.get("rmse"),
                r2=raw_entry.get("r2"),
            )
            if entry["id"] in seen_ids:
                raise ValueError(f"Duplicate model id: {entry['id']!r}")
            seen_ids.add(entry["id"])
            entries.append(entry)

    models_out: list[dict[str, Any]] = [dict(entry) for entry in entries]
    return {
        "models": models_out,
        "best_model": _select_best_model(entries),
        "dataset": validated_dataset,
    }
