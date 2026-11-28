"""Library service: file storage helpers (pure, no DB access)."""

import csv
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import UploadFile

UPLOAD_DIR = Path(os.getenv("DIGIRES_UPLOAD_DIR", "./uploads"))
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB


class LibraryService:
    @staticmethod
    def _parse_datetime(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    @staticmethod
    def _infer_resolution_minutes(
        rows: list[dict[str, str]], date_col: str
    ) -> int | None:
        parsed = [
            parsed_at
            for row in rows[:10]
            if (parsed_at := LibraryService._parse_datetime(row.get(date_col)))
            is not None
        ]
        deltas = [
            int((right - left).total_seconds() // 60)
            for left, right in zip(parsed, parsed[1:], strict=False)
            if right > left
        ]
        if not deltas:
            return None
        return sorted(deltas)[len(deltas) // 2]

    @staticmethod
    def get_dataset_upload_path(workspace_id: int) -> Path:
        """Return (and create) the per-workspace dataset directory."""
        path = UPLOAD_DIR / str(workspace_id) / "datasets"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def get_reference_upload_path(workspace_id: int) -> Path:
        """Return (and create) the per-workspace reference directory."""
        path = UPLOAD_DIR / str(workspace_id) / "references"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    async def save_uploaded_file(
        upload_file: UploadFile,
        dest_dir: Path,
        content: bytes | None = None,
    ) -> tuple[str, int]:
        """Persist *upload_file* to *dest_dir*.

        If *content* is supplied (already read by the caller for size-checking)
        it is written directly so the file doesn't have to be read twice.

        Returns ``(relative_path_from_UPLOAD_DIR, size_bytes)``.
        """
        original_name = upload_file.filename or "upload"
        safe_name = f"{uuid.uuid4().hex}_{Path(original_name).name}"
        dest_path = dest_dir / safe_name

        if content is None:
            content = await upload_file.read()

        dest_path.write_bytes(content)

        relative_path = str(dest_path.relative_to(UPLOAD_DIR))
        return relative_path, len(content)

    @staticmethod
    def count_csv_rows(file_path: Path) -> int | None:
        """Count data rows in a CSV file (header row excluded)."""
        try:
            with open(file_path, newline="", encoding="utf-8-sig") as f:
                total = sum(1 for _ in csv.reader(f))
            return max(total - 1, 0)  # subtract header
        except Exception:
            return None

    @staticmethod
    def extract_csv_metadata(file_path: Path) -> dict[str, Any] | None:
        """Extract column names and optional first/last timestamps from a CSV."""
        try:
            with open(file_path, newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                columns = list(reader.fieldnames or [])
                if not columns:
                    return None

                rows = list(reader)
                metadata: dict[str, Any] = {"columns": columns}

                if rows:
                    # Heuristically locate a date/time column
                    date_col: str | None = next(
                        (
                            c
                            for c in columns
                            if any(
                                kw in c.lower()
                                for kw in ("date", "time", "timestamp", "datetime")
                            )
                        ),
                        None,
                    )
                    if date_col:
                        metadata["first_date"] = rows[0].get(date_col)
                        metadata["last_date"] = rows[-1].get(date_col)
                        resolution = LibraryService._infer_resolution_minutes(
                            rows, date_col
                        )
                        if resolution is not None:
                            metadata["resolution_minutes"] = resolution

                return metadata
        except Exception:
            return None

    @staticmethod
    def read_csv_preview(
        file_path: Path, max_rows: int = 50
    ) -> tuple[list[str], list[dict[str, str]]]:
        """Return ``(columns, first_N_rows)`` from a CSV file."""
        try:
            with open(file_path, newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                columns = list(reader.fieldnames or [])
                rows: list[dict[str, str]] = []
                for _, row in zip(range(max_rows), reader):
                    rows.append({k: (v or "") for k, v in row.items() if k})
            return columns, rows
        except Exception:
            return [], []
