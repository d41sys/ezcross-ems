"""Dataset continuous data-quality scoring service feeding P1 alert rules (P18)."""

from __future__ import annotations

import csv
import logging
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from fastapi import HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.alerts import (
    ColumnQualityRead,
    DataQualityGrade,
    DataQualityIssueRead,
    DataQualitySeverity,
    DatasetQualityCheckRequest,
    DatasetQualityRead,
)
from app.services.alert_rule_service import AlertRuleService
from app.services.calculations.data_quality_score import (
    compute_data_quality_score,
    score_to_grade,
)
from app.services.library_service import LibraryService

logger = logging.getLogger(__name__)

_TIMESTAMP_HINTS = frozenset(
    {"timestamp", "datetime", "date", "time", "ts", "utc_timestamp", "index"}
)
_MAX_QUALITY_ROWS = 100_000


def _looks_like_timestamp(value: str | None) -> bool:
    if not value:
        return False
    text = value.strip()
    if len(text) < 8:
        return False
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _is_finite_float_str(value: str | None) -> bool:
    if not value:
        return False
    cleaned = value.strip()
    if not cleaned:
        return False
    try:
        parsed = float(cleaned)
    except ValueError:
        return False
    return math.isfinite(parsed)


def _read_csv_columns(
    file_path: Path,
) -> tuple[int, list[str] | None, dict[str, list[Any]]]:
    """Read CSV rows into optional timestamps and numeric columns mapping."""
    rows: list[dict[str, str]] = []
    fieldnames: list[str] = []

    for encoding in ("utf-8-sig", "latin-1"):
        try:
            with file_path.open("r", encoding=encoding, newline="") as fh:
                reader = csv.DictReader(fh)
                fieldnames = [
                    name for name in (reader.fieldnames or []) if name is not None
                ]
                for idx, row in enumerate(reader):
                    if idx >= _MAX_QUALITY_ROWS:
                        break
                    rows.append(row)
            break
        except UnicodeDecodeError:
            rows = []
            fieldnames = []

    if not fieldnames:
        return 0, None, {}

    timestamp_col: str | None = None
    for col in fieldnames:
        if col.strip().lower() in _TIMESTAMP_HINTS:
            timestamp_col = col
            break

    if timestamp_col is None and rows:
        sample = rows[:10]
        for col in fieldnames:
            non_empty = [r.get(col, "") for r in sample if (r.get(col) or "").strip()]
            if non_empty and all(_looks_like_timestamp(v) for v in non_empty):
                timestamp_col = col
                break

    timestamps: list[str] | None = (
        [str(r.get(timestamp_col) or "") for r in rows]
        if timestamp_col is not None
        else None
    )

    numeric_columns: dict[str, list[Any]] = {}
    for col in fieldnames:
        if col == timestamp_col:
            continue
        col_values: list[Any] = [r.get(col) for r in rows]
        if any(
            _is_finite_float_str(str(v) if v is not None else "") for v in col_values
        ):
            numeric_columns[col] = col_values

    return len(rows), timestamps, numeric_columns


def _to_column_read(column: str, result: dict[str, Any]) -> ColumnQualityRead:
    raw_issues = result.get("issues") or []
    issues = [
        DataQualityIssueRead(
            code=str(item["code"]),
            severity=cast(DataQualitySeverity, str(item["severity"])),
            count=int(item["count"]),
            message=str(item["message"]),
            column=item.get("column"),
        )
        for item in raw_issues
    ]
    return ColumnQualityRead(
        column=column,
        total_points=int(result["total_points"]),
        missing_count=int(result["missing_count"]),
        missing_pct=float(result["missing_pct"]),
        gap_count=int(result["gap_count"]),
        spike_count=int(result["spike_count"]),
        stuck_run_count=int(result["stuck_run_count"]),
        stuck_points=int(result["stuck_points"]),
        out_of_bounds_count=int(result["out_of_bounds_count"]),
        quality_score=float(result["quality_score"]),
        grade=cast(DataQualityGrade, str(result["grade"])),
        issues=issues,
    )


class DatasetQualityService:
    """Compute, persist, and alert on continuous dataset data-quality scores."""

    @staticmethod
    async def check_dataset_quality(
        db: AsyncSession,
        *,
        dataset_id: int,
        user_id: int,
        request: DatasetQualityCheckRequest | None = None,
    ) -> DatasetQualityRead:
        ds = await LibraryService.get_dataset_for_user(
            db, dataset_id=dataset_id, user_id=user_id
        )
        req = request or DatasetQualityCheckRequest()

        if req.values is not None:
            total_rows = len(req.values)
            timestamps: list[str] | None = req.timestamps
            numeric_columns: dict[str, list[Any]] = {"value": list(req.values)}
        else:
            file_path = LibraryService.resolve_upload_path(ds.file_path)
            if not file_path.exists():
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Dataset file not found on disk",
                )
            total_rows, timestamps, numeric_columns = _read_csv_columns(file_path)

        column_results: list[ColumnQualityRead] = []
        aggregated_issues: list[DataQualityIssueRead] = []
        total_cells = 0
        total_missing = 0
        dataset_gap_count = 0

        for idx, (col_name, col_values) in enumerate(numeric_columns.items()):
            raw = compute_data_quality_score(
                {
                    "values": col_values,
                    "timestamps": timestamps if idx == 0 else None,
                    "expected_interval_minutes": req.expected_interval_minutes,
                    "min_bound": req.min_bound,
                    "max_bound": req.max_bound,
                    "stuck_run_threshold": req.stuck_run_threshold,
                    "spike_z_threshold": req.spike_z_threshold,
                    "column_name": col_name,
                }
            )
            col_read = _to_column_read(col_name, raw)
            column_results.append(col_read)
            aggregated_issues.extend(col_read.issues)
            total_cells += col_read.total_points
            total_missing += col_read.missing_count
            if idx == 0:
                dataset_gap_count = col_read.gap_count

        if column_results:
            overall_score = round(
                sum(c.quality_score for c in column_results) / len(column_results),
                2,
            )
            missing_pct = (
                round((total_missing / total_cells) * 100.0, 2)
                if total_cells > 0
                else 0.0
            )
        else:
            overall_score = 0.0
            missing_pct = 0.0
            aggregated_issues.append(
                DataQualityIssueRead(
                    code="no_numeric_columns",
                    severity="critical",
                    count=0,
                    message="Dataset contains no numeric columns to score.",
                )
            )

        grade = cast(DataQualityGrade, score_to_grade(overall_score))
        checked_at = datetime.now(UTC)
        spike_count = sum(c.spike_count for c in column_results)
        stuck_run_count = sum(c.stuck_run_count for c in column_results)
        stuck_points = sum(c.stuck_points for c in column_results)
        out_of_bounds_count = sum(c.out_of_bounds_count for c in column_results)

        quality_report = DatasetQualityRead(
            dataset_id=ds.id,
            dataset_name=ds.name,
            checked_at=checked_at,
            overall_score=overall_score,
            grade=grade,
            total_rows=total_rows,
            columns_checked=len(column_results),
            missing_pct=missing_pct,
            gap_count=dataset_gap_count,
            spike_count=spike_count,
            stuck_run_count=stuck_run_count,
            stuck_points=stuck_points,
            out_of_bounds_count=out_of_bounds_count,
            columns=column_results,
            issues=aggregated_issues,
            notifications_created=0,
        )

        # Persist summary into dataset.metadata_["data_quality"]
        existing_meta = dict(ds.metadata_) if isinstance(ds.metadata_, dict) else {}
        existing_meta["data_quality"] = quality_report.model_dump(mode="json")
        ds.metadata_ = existing_meta
        try:
            await db.commit()
            await db.refresh(ds)
        except SQLAlchemyError:
            await db.rollback()
            raise

        notifications_created = 0
        if req.notify:
            try:
                issue_summary = (
                    f"{len(aggregated_issues)} issue(s) detected"
                    if aggregated_issues
                    else "no issues detected"
                )
                created = await AlertRuleService.evaluate_and_notify(
                    db,
                    user_id=user_id,
                    rule_type="data_quality_low",
                    metric="quality_score",
                    value=overall_score,
                    title=f"Low data quality: {ds.name} ({overall_score:.1f}/100)",
                    body=(
                        f"Dataset '{ds.name}' scored {overall_score:.1f}/100 "
                        f"({grade}) with {issue_summary}."
                    ),
                    workspace_id=ds.workspace_id,
                    metadata={
                        "dataset_id": ds.id,
                        "dataset_name": ds.name,
                        "grade": grade,
                        "overall_score": overall_score,
                        "href": "/dashboard/alerts",
                    },
                    auto_notify_if_no_rule=False,
                )
                notifications_created = len(created)
            except Exception as exc:
                logger.warning(
                    "Alert evaluation failed after dataset %d quality check: %s",
                    ds.id,
                    exc,
                )

        return quality_report.model_copy(
            update={"notifications_created": notifications_created}
        )

    @staticmethod
    async def get_dataset_quality(
        db: AsyncSession,
        *,
        dataset_id: int,
        user_id: int,
    ) -> DatasetQualityRead:
        ds = await LibraryService.get_dataset_for_user(
            db, dataset_id=dataset_id, user_id=user_id
        )
        meta = ds.metadata_ if isinstance(ds.metadata_, dict) else {}
        stored = meta.get("data_quality")
        if isinstance(stored, dict):
            try:
                return DatasetQualityRead.model_validate(stored)
            except Exception:
                logger.debug(
                    "Stored data_quality metadata on dataset %d invalid; recomputing",
                    ds.id,
                )

        return await DatasetQualityService.check_dataset_quality(
            db,
            dataset_id=dataset_id,
            user_id=user_id,
            request=DatasetQualityCheckRequest(notify=False),
        )
