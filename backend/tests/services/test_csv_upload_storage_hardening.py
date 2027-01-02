"""Hardening and regression tests for Issue #211:
- backend/app/services/environment_file_storage.py
- backend/app/services/csv_parser.py
- backend/app/services/dataset_validation.py
"""

from __future__ import annotations

import csv
import math
import os
import stat
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.services import csv_parser, environment_file_storage
from app.services.csv_parser import (
    _detect_resolution,
    _find_numeric_column,
    _normalise,
    _parse_timestamp,
    _parse_value,
    _resample_to_hourly,
    parse_demand_csv,
    parse_pv_generation_csv,
)
from app.services.dataset_validation import (
    DatasetValidationError,
    validate_dataset_frame,
)
from app.services.environment_file_storage import (
    _sanitize_filename,
    store_environment_input_file,
)


class _ChunkedUploadFile:
    """Test double that yields fixed-size chunks and records read calls."""

    def __init__(
        self,
        chunks: list[bytes],
        *,
        filename: str | None = "upload.csv",
        content_type: str | None = "text/csv",
    ) -> None:
        self._chunks = list(chunks)
        self.filename = filename
        self.content_type = content_type
        self.read_calls = 0

    async def read(self, size: int = -1) -> bytes:
        self.read_calls += 1
        if not self._chunks:
            return b""
        return self._chunks.pop(0)


class _NoArgUploadFile:
    """Test double whose ``read()`` accepts no ``size`` argument."""

    def __init__(
        self,
        payload: bytes,
        *,
        filename: str | None = "upload.csv",
        content_type: str | None = "text/csv",
    ) -> None:
        self._payload = payload
        self.filename = filename
        self.content_type = content_type

    async def read(self) -> bytes:
        return self._payload


def _valid_demand_bytes(rows: int = 24) -> bytes:
    start = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    lines = ["timestamp,demand_kw"]
    for idx in range(rows):
        ts = (start + timedelta(hours=idx)).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines.append(f"{ts},{1.5 + idx * 0.1:.2f}")
    return "\n".join(lines).encode("utf-8")


def _valid_pv_bytes(rows: int = 24) -> bytes:
    start = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    lines = ["timestamp,pv_kw"]
    for idx in range(rows):
        ts = (start + timedelta(hours=idx)).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines.append(f"{ts},{0.0 if idx < 6 else 2.5:.2f}")
    return "\n".join(lines).encode("utf-8")


# ---------------------------------------------------------------------------
# environment_file_storage.py
# ---------------------------------------------------------------------------


class TestEnvironmentFileStorageHardening:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_env_id", [0, -5, True, False, "42"])
    async def test_rejects_invalid_environment_id(
        self, bad_env_id: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")
        upload = _ChunkedUploadFile([_valid_demand_bytes()])

        with pytest.raises(HTTPException) as exc_info:
            await store_environment_input_file(
                environment_id=bad_env_id,
                category="demand",
                upload=upload,  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc_info.value.status_code == 400
        assert "environment_id" in exc_info.value.detail

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_category", ["unknown", "", "DEMAND", 123])
    async def test_rejects_invalid_category(
        self, bad_category: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")
        upload = _ChunkedUploadFile([_valid_demand_bytes()])

        with pytest.raises(HTTPException) as exc_info:
            await store_environment_input_file(
                environment_id=1,
                category=bad_category,
                upload=upload,  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc_info.value.status_code == 400
        assert "category" in exc_info.value.detail.lower()

    @pytest.mark.asyncio
    async def test_rejects_unsupported_content_type(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")
        upload = _ChunkedUploadFile(
            [_valid_demand_bytes()], content_type="application/pdf"
        )
        with pytest.raises(HTTPException) as exc_info:
            await store_environment_input_file(
                environment_id=1,
                category="demand",
                upload=upload,  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc_info.value.status_code == 400
        assert "Unsupported file type" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_bounded_chunked_read_aborts_immediately_over_limit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")
        monkeypatch.setattr(environment_file_storage, "_MAX_FILE_SIZE", 100)
        upload = _ChunkedUploadFile([b"a" * 60, b"b" * 60, b"c" * 60, b"d" * 60])

        with pytest.raises(HTTPException) as exc_info:
            await store_environment_input_file(
                environment_id=1,
                category="demand",
                upload=upload,  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "File too large. Maximum size is 50 MB."
        # Must abort right on the second chunk without reading chunks 3 & 4.
        assert upload.read_calls == 2

    @pytest.mark.asyncio
    async def test_no_arg_upload_fallback_handles_valid_empty_and_oversized(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")
        monkeypatch.setattr(
            environment_file_storage, "get_environment", AsyncMock(return_value=None)
        )

        # Valid
        ok_upload = _NoArgUploadFile(_valid_demand_bytes(), filename="ok.csv")
        result = await store_environment_input_file(
            environment_id=7,
            category="demand",
            upload=ok_upload,  # type: ignore[arg-type]
            db=AsyncMock(),
        )
        assert result["fileName"] == "ok.csv"
        assert Path(result["filePath"]).exists()

        # Empty
        with pytest.raises(HTTPException) as empty_exc:
            await store_environment_input_file(
                environment_id=7,
                category="demand",
                upload=_NoArgUploadFile(b""),  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert empty_exc.value.status_code == 400
        assert "empty" in empty_exc.value.detail.lower()

        # Oversized
        monkeypatch.setattr(environment_file_storage, "_MAX_FILE_SIZE", 10)
        with pytest.raises(HTTPException) as big_exc:
            await store_environment_input_file(
                environment_id=7,
                category="demand",
                upload=_NoArgUploadFile(b"x" * 20),  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert big_exc.value.status_code == 400
        assert "File too large" in big_exc.value.detail

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("../../etc/passwd", "passwd"),
            (r"C:\Users\alice\..\secret.csv", "secret.csv"),
            ("report\x00\r\n\t\x1f\x7f.csv", "report.csv"),
            (None, "1_demand.csv"),
            ("", "1_demand.csv"),
            (".", "1_demand.csv"),
            ("..", "1_demand.csv"),
            ("../../..", "1_demand.csv"),
            ("nested/dir/", "1_demand.csv"),
            ("\x00\x01\x02", "1_demand.csv"),
            ("   ", "1_demand.csv"),
        ],
    )
    def test_sanitize_filename_strips_paths_and_control_chars(
        self, raw: str | None, expected: str
    ) -> None:
        assert _sanitize_filename(raw, "1_demand.csv") == expected

    def test_sanitize_filename_caps_length_and_handles_long_suffix(self) -> None:
        long_csv = f"{'a' * 300}.csv"
        sanitized = _sanitize_filename(long_csv, "1_demand.csv")
        assert len(sanitized) == 255
        assert sanitized.endswith(".csv")

        long_suffix = f"a.{'b' * 300}"
        sanitized_long_suffix = _sanitize_filename(long_suffix, "1_demand.csv")
        assert len(sanitized_long_suffix) == 255

        dots_after_trim = f"..{' ' * 260}"
        assert _sanitize_filename(dots_after_trim, "1_demand.csv") == "1_demand.csv"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "payload",
        [
            b"\x00header,val\n1,2\n",
            b"   \n\t\n",
            b",,\n1,2\n",
            b"building,area_m2\n",
            b"building,area_m2\n   ,  \n",
        ],
    )
    async def test_building_parameter_rejects_invalid_csv_with_http_400(
        self, payload: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")
        upload = _ChunkedUploadFile([payload], filename="params.csv")
        with pytest.raises(HTTPException) as exc_info:
            await store_environment_input_file(
                environment_id=3,
                category="building-parameter",
                upload=upload,  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc_info.value.status_code == 400

    @pytest.mark.asyncio
    async def test_building_parameter_handles_csv_error_as_http_400(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")

        def _boom(*_args: Any, **_kwargs: Any) -> Any:
            raise csv.Error("bad quoting")

        monkeypatch.setattr(csv, "reader", _boom)
        upload = _ChunkedUploadFile([b"a,b\n1,2\n"], filename="params.csv")
        with pytest.raises(HTTPException) as exc_info:
            await store_environment_input_file(
                environment_id=3,
                category="building-parameter",
                upload=upload,  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc_info.value.status_code == 400
        assert "Invalid building parameter CSV" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_building_parameter_accepts_bom_semicolon_and_latin1(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")
        monkeypatch.setattr(
            environment_file_storage, "get_environment", AsyncMock(return_value=None)
        )

        # UTF-8 BOM + semicolon
        bom_payload = "\ufeffbuilding;floor_area_m2\nB1;250\n".encode("utf-8-sig")
        res1 = await store_environment_input_file(
            environment_id=4,
            category="building-parameter",
            upload=_ChunkedUploadFile([bom_payload], filename="bom.csv"),  # type: ignore[arg-type]
            db=AsyncMock(),
        )
        assert Path(res1["filePath"]).read_bytes() == bom_payload

        # Latin-1 encoded European characters
        latin1_payload = "building,temp_°C,area_m²\nB1,21.5,120\n".encode("latin-1")
        res2 = await store_environment_input_file(
            environment_id=4,
            category="building-parameter",
            upload=_ChunkedUploadFile([latin1_payload], filename="latin1.csv"),  # type: ignore[arg-type]
            db=AsyncMock(),
        )
        assert Path(res2["filePath"]).read_bytes() == latin1_payload

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("category", "payload"),
        [
            ("demand", b"timestamp,demand_kw\n2026-01-01 00:00:00,-5.0\n"),
            ("demand", b"timestamp,demand_kw\n2026-01-01 00:00:00,inf\n"),
            ("production", b"timestamp,pv_kw\n2026-01-01 00:00:00,nan\n"),
            ("production", b"timestamp,pv_kw\n2026-01-01 00:00:00,\x001.0\n"),
        ],
    )
    async def test_parse_value_errors_translated_to_http_400(
        self,
        category: environment_file_storage.StoredUploadKind,
        payload: bytes,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")
        upload = _ChunkedUploadFile([payload], filename="bad.csv")
        with pytest.raises(HTTPException) as exc_info:
            await store_environment_input_file(
                environment_id=2,
                category=category,
                upload=upload,  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc_info.value.status_code == 400

    @pytest.mark.asyncio
    async def test_secure_atomic_write_permissions_and_overwrite(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "storage-root"
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", root)
        monkeypatch.setattr(
            environment_file_storage, "get_environment", AsyncMock(return_value=None)
        )

        payload_v1 = _valid_pv_bytes(12)
        payload_v2 = _valid_pv_bytes(24)

        res1 = await store_environment_input_file(
            environment_id=9,
            category="production",
            upload=_ChunkedUploadFile(
                [payload_v1[:30], payload_v1[30:]], filename="pv1.csv"
            ),  # type: ignore[arg-type]
            db=AsyncMock(),
        )
        stored_path = Path(res1["filePath"])
        assert stored_path.read_bytes() == payload_v1
        assert stat.S_IMODE(root.stat().st_mode) == 0o700
        assert stat.S_IMODE(stored_path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(stored_path.stat().st_mode) == 0o600
        assert list(stored_path.parent.glob("*.tmp")) == []

        # Atomic overwrite preserves permissions and leaves no temp files
        res2 = await store_environment_input_file(
            environment_id=9,
            category="production",
            upload=_ChunkedUploadFile([payload_v2], filename="pv2.csv"),  # type: ignore[arg-type]
            db=AsyncMock(),
        )
        assert res2["filePath"] == str(stored_path)
        assert stored_path.read_bytes() == payload_v2
        assert stat.S_IMODE(stored_path.stat().st_mode) == 0o600
        assert list(stored_path.parent.glob("*.tmp")) == []

    @pytest.mark.asyncio
    async def test_refuses_symlinks_on_root_dir_and_target_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_dir = tmp_path / "real"
        real_dir.mkdir()
        outside_file = tmp_path / "outside.csv"
        outside_file.write_text("do not overwrite", encoding="utf-8")

        # 1. Symlinked storage root
        sym_root = tmp_path / "sym-root"
        sym_root.symlink_to(real_dir)
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", sym_root)
        with pytest.raises(HTTPException) as exc1:
            await store_environment_input_file(
                environment_id=1,
                category="demand",
                upload=_ChunkedUploadFile([_valid_demand_bytes()]),  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc1.value.status_code == 400
        assert "symlink" in exc1.value.detail.lower()

        # 2. Symlinked target_dir
        clean_root = tmp_path / "clean-root"
        clean_root.mkdir()
        (clean_root / "5").symlink_to(real_dir)
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", clean_root)
        with pytest.raises(HTTPException) as exc2:
            await store_environment_input_file(
                environment_id=5,
                category="demand",
                upload=_ChunkedUploadFile([_valid_demand_bytes()]),  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc2.value.status_code == 400
        assert "symlink" in exc2.value.detail.lower()

        # 3. Symlinked target_path
        env_dir = clean_root / "6"
        env_dir.mkdir()
        (env_dir / "6_demand.csv").symlink_to(outside_file)
        with pytest.raises(HTTPException) as exc3:
            await store_environment_input_file(
                environment_id=6,
                category="demand",
                upload=_ChunkedUploadFile([_valid_demand_bytes()]),  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc3.value.status_code == 400
        assert "symlink" in exc3.value.detail.lower()
        assert outside_file.read_text(encoding="utf-8") == "do not overwrite"

    @pytest.mark.asyncio
    async def test_refuses_non_directory_root_and_directory_target_and_cleans_tmp(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            environment_file_storage, "get_environment", AsyncMock(return_value=None)
        )

        # Non-directory storage root
        file_root = tmp_path / "file-root"
        file_root.write_text("not a dir", encoding="utf-8")
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", file_root)
        with pytest.raises(HTTPException) as exc1:
            await store_environment_input_file(
                environment_id=1,
                category="demand",
                upload=_ChunkedUploadFile([_valid_demand_bytes()]),  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc1.value.status_code == 400

        # Target file path is actually a directory
        clean_root = tmp_path / "clean-root-2"
        (clean_root / "8" / "8_demand.csv").mkdir(parents=True)
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", clean_root)
        with pytest.raises(HTTPException) as exc2:
            await store_environment_input_file(
                environment_id=8,
                category="demand",
                upload=_ChunkedUploadFile([_valid_demand_bytes()]),  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert exc2.value.status_code == 400

        # Failure during os.replace cleans up temp file
        def _fail_replace(_src: Path, _dst: Path) -> None:
            raise OSError("simulated replace failure")

        monkeypatch.setattr(os, "replace", _fail_replace)
        with pytest.raises(OSError, match="simulated replace failure"):
            await store_environment_input_file(
                environment_id=10,
                category="demand",
                upload=_ChunkedUploadFile([_valid_demand_bytes()]),  # type: ignore[arg-type]
                db=AsyncMock(),
            )
        assert list((clean_root / "10").glob("*.tmp")) == []

    @pytest.mark.asyncio
    async def test_clones_environment_metadata_and_guards_corrupt_uploaded_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "st")

        original_list = [
            {"category": "demand", "fileName": "old.csv"},
            {"category": "production", "fileName": "keep.csv"},
            "corrupt-non-dict-entry",
        ]
        original_meta = {"existing_key": "preserve", "uploaded_files": original_list}
        env = SimpleNamespace(id=12, metadata_=original_meta)

        get_mock = AsyncMock(return_value=env)
        update_mock = AsyncMock()
        monkeypatch.setattr(environment_file_storage, "get_environment", get_mock)
        monkeypatch.setattr(environment_file_storage, "update_environment", update_mock)

        result = await store_environment_input_file(
            environment_id=12,
            category="demand",
            upload=_ChunkedUploadFile(
                [_valid_demand_bytes()], filename="../../new_demand.csv"
            ),  # type: ignore[arg-type]
            db=AsyncMock(),
        )
        assert result["fileName"] == "new_demand.csv"

        update_mock.assert_awaited_once()
        assert update_mock.await_args is not None
        passed_metadata = update_mock.await_args.kwargs["metadata"]
        # Must be a fresh dict & list, never mutating original_meta in place
        assert passed_metadata is not original_meta
        assert passed_metadata["uploaded_files"] is not original_list
        assert original_meta["uploaded_files"] is original_list
        assert len(original_list) == 3

        assert passed_metadata["existing_key"] == "preserve"
        categories = [entry["category"] for entry in passed_metadata["uploaded_files"]]
        assert categories == ["production", "demand"]

        # Non-list uploaded_files in metadata_ is safely replaced
        env_corrupt = SimpleNamespace(id=13, metadata_={"uploaded_files": "not-a-list"})
        monkeypatch.setattr(
            environment_file_storage,
            "get_environment",
            AsyncMock(return_value=env_corrupt),
        )
        update_mock2 = AsyncMock()
        monkeypatch.setattr(
            environment_file_storage, "update_environment", update_mock2
        )
        await store_environment_input_file(
            environment_id=13,
            category="demand",
            upload=_ChunkedUploadFile([_valid_demand_bytes()]),  # type: ignore[arg-type]
            db=AsyncMock(),
        )
        assert update_mock2.await_args is not None
        passed_meta2 = update_mock2.await_args.kwargs["metadata"]
        assert len(passed_meta2["uploaded_files"]) == 1


# ---------------------------------------------------------------------------
# csv_parser.py
# ---------------------------------------------------------------------------


class TestCsvParserHardening:
    @pytest.mark.parametrize(
        "bad_payload",
        [
            b"",
            b"   \n\t  \n",
            b"timestamp,demand_kw\n2026-01-01 00:00:00,1.0\x00\n",
            b"\xff\xfe\xfd",
            b"timestamp,demand_kw\n",
            b"col_a,col_b\nfoo,bar\n",
        ],
    )
    def test_rejects_empty_nul_invalid_utf8_and_unparseable_payloads(
        self, bad_payload: bytes
    ) -> None:
        with pytest.raises(ValueError):
            parse_demand_csv(bad_payload)

    def test_translates_csv_error_to_value_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _boom(*_args: Any, **_kwargs: Any) -> Any:
            raise csv.Error("unexpected end of data")

        monkeypatch.setattr(csv, "reader", _boom)
        with pytest.raises(ValueError, match="Malformed CSV content"):
            parse_demand_csv(b"timestamp,demand_kw\n2026-01-01 00:00:00,1.0\n")

    def test_strips_utf8_bom_before_header_normalisation_and_delimiter_detection(
        self,
    ) -> None:
        assert _normalise("\ufefftimestamp") == "timestamp"
        assert _normalise('"\ufeffTimestamp"') == "timestamp"

        bom_csv = (
            "\ufefftimestamp;demand_kw\n"
            "2026-01-01T00:00:00Z;1,5\n"
            "2026-01-01T00:15:00Z;2,5\n"
            "2026-01-01T00:30:00Z;3,5\n"
            "2026-01-01T00:45:00Z;4,5\n"
        ).encode("utf-8-sig")
        result = parse_demand_csv(bom_csv, expected_hours=1, preserve_resolution=True)
        assert result.resolution_minutes == 15
        assert result.values == [1.5, 2.5, 3.5, 4.5]
        assert result.preview[0]["timestamp"] == "2026-01-01T00:00:00Z"

    @pytest.mark.parametrize(
        "non_finite",
        ["inf", "-inf", "+inf", "Infinity", "-Infinity", "1e500", "+nan", "-nan"],
    )
    def test_parse_value_and_parsers_reject_non_finite_values(
        self, non_finite: str
    ) -> None:
        with pytest.raises(ValueError, match="Non-finite"):
            _parse_value(non_finite)

        payload = f"timestamp,demand_kw\n2026-01-01 00:00:00,{non_finite}\n".encode()
        with pytest.raises(ValueError, match="Non-finite"):
            parse_demand_csv(payload)

        pv_payload = f"timestamp,pv_kw\n2026-01-01 00:00:00,{non_finite}\n".encode()
        with pytest.raises(ValueError, match="Non-finite"):
            parse_pv_generation_csv(pv_payload)

    @pytest.mark.parametrize(
        "payload",
        [
            b"inf\n10.0\n20.0\n",
            b"-inf\n10.0\n20.0\n",
            b"Infinity\n10.0\n20.0\n",
            b"nan\n10.0\n20.0\n",
            b"1e500\n10.0\n20.0\n",
        ],
    )
    def test_headerless_non_finite_row0_is_not_discarded_as_header(
        self, payload: bytes
    ) -> None:
        with pytest.raises(ValueError):
            parse_demand_csv(payload)

        with pytest.raises(ValueError):
            parse_pv_generation_csv(payload)

    @pytest.mark.parametrize("missing", ["", "nan", "NaN", "null", "None"])
    def test_parse_value_treats_missing_markers_as_nan_and_parsers_reject(
        self, missing: str
    ) -> None:
        assert math.isnan(_parse_value(missing))
        payload = f"timestamp,demand_kw\n2026-01-01 00:00:00,{missing}\n".encode()
        with pytest.raises(ValueError, match="NaN/empty"):
            parse_demand_csv(payload)

    def test_find_numeric_column_rejects_empty_ragged_and_non_finite_columns(
        self,
    ) -> None:
        assert _find_numeric_column(["a", "b"], []) is None
        # Ragged rows where idx >= len(row) for every sampled row
        assert _find_numeric_column(["a", "b"], [["not_a_num"], ["still_text"]]) is None
        # Non-finite columns skipped in favor of real finite column
        rows = [
            ["nan", "inf", "-inf", "", "4.2"],
            ["nan", "inf", "-inf", "", "5.8"],
        ]
        assert _find_numeric_column(["c0", "c1", "c2", "c3", "c4"], rows) == 4
        # Column with only non-finite returns None
        assert _find_numeric_column(["c0", "c1"], [["inf", "nan"]]) is None

    def test_resample_to_hourly_excludes_non_finite_and_uses_fsum(self) -> None:
        # Catastrophic cancellation case: bare sum([1e16, 1.0, -1e16, 3.0]) == 3.0 (avg 0.75),
        # whereas math.fsum gives exact 4.0 (avg 1.0).
        result = _resample_to_hourly(
            [
                1e16,
                1.0,
                -1e16,
                3.0,
                float("inf"),
                float("-inf"),
                float("nan"),
                8.0,
                float("inf"),
                float("nan"),
                float("-inf"),
                float("nan"),
            ],
            4,
        )
        assert result == [1.0, 8.0, 0.0]

    def test_parse_timestamp_iso8601_tz_fractional_and_mixed_resolution(self) -> None:
        ts_z = _parse_timestamp("2025-01-01T00:00:00Z")
        ts_lower_z = _parse_timestamp("2025-01-01T00:15:00.123z")
        ts_offset = _parse_timestamp("2025-01-01T01:30:00+01:00")
        ts_eu = _parse_timestamp("01/01/2025 00:45:00")

        assert ts_z == datetime(2025, 1, 1, 0, 0, 0)
        assert ts_lower_z == datetime(2025, 1, 1, 0, 15, 0, 123000)
        assert ts_offset == datetime(2025, 1, 1, 0, 30, 0)
        assert ts_eu == datetime(2025, 1, 1, 0, 45, 0)
        assert _parse_timestamp("") is None
        assert _parse_timestamp("not-a-timestamp") is None

        # Mixing tz-aware and naive datetimes directly in _detect_resolution never raises TypeError
        mixed = [
            datetime(2025, 1, 1, 0, 0, tzinfo=UTC),
            datetime(2025, 1, 1, 0, 15),
            datetime(2025, 1, 1, 1, 30, tzinfo=timezone(timedelta(hours=1))),
        ]
        assert _detect_resolution(mixed) == 15
        assert _detect_resolution([datetime(2025, 1, 1, 0, 0)]) == 60
        assert (
            _detect_resolution([datetime(2025, 1, 1, 0, 0), datetime(2025, 1, 1, 0, 0)])
            == 60
        )

    def test_csv_parser_headerless_truncation_short_series_and_ragged_rows(
        self,
    ) -> None:
        # Headerless 96 rows with expected_hours=24 -> guessed as 15-min and resampled to 24h
        headerless_15m = "\n".join(str(i % 4 + 1) for i in range(96)).encode("utf-8")
        res_15m = parse_demand_csv(headerless_15m, expected_hours=24)
        assert res_15m.resolution_minutes == 15
        assert res_15m.output_resolution_minutes == 60
        assert len(res_15m.values) == 24

        # Truncation when rows exceed expected_hours
        long_csv = "timestamp,pv_kw\n" + "\n".join(
            f"2026-01-01T{h:02d}:00:00Z,{float(h)}" for h in range(10)
        )
        truncated = parse_pv_generation_csv(long_csv.encode("utf-8"), expected_hours=6)
        assert len(truncated.values) == 6
        assert any("Truncating" in w for w in truncated.warnings)

        # Ragged row skipped with warning; non-matching custom header uses fallback numeric col
        ragged_csv = (
            b"custom_label,custom_watts\nrow1,10.0\nrow2_only_one_col\nrow3,20.0\n"
        )
        ragged_res = parse_demand_csv(ragged_csv, expected_hours=2)
        assert ragged_res.values == [10.0, 20.0]
        assert any("missing value column" in w for w in ragged_res.warnings)

        # Defense-in-depth non-finite guard when _extract_values returns non-finite
        monkey_orig = csv_parser._extract_values
        try:
            csv_parser._extract_values = lambda *_a, **_k: (  # type: ignore[assignment]
                [float("inf")],
                [],
                0,
                [],
            )
            with pytest.raises(ValueError, match="non-finite"):
                parse_demand_csv(b"demand\n1.0\n")
        finally:
            csv_parser._extract_values = monkey_orig  # type: ignore[assignment]

        # Negative value rejection on PV
        with pytest.raises(ValueError, match="negative"):
            parse_pv_generation_csv(b"pv_kw\n-1.0\n")

        # All rows missing value column -> ValueError instead of silent empty values
        with pytest.raises(ValueError, match="no valid numeric values"):
            parse_demand_csv(b"label,demand_kw\nonly_label\n")


# ---------------------------------------------------------------------------
# dataset_validation.py
# ---------------------------------------------------------------------------


class TestDatasetValidationHardening:
    def test_rejects_missing_directory_broken_symlink_and_nul_path(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(DatasetValidationError, match="not found"):
            validate_dataset_frame(tmp_path / "missing.csv")

        subdir = tmp_path / "folder"
        subdir.mkdir()
        with pytest.raises(DatasetValidationError, match="not a regular file"):
            validate_dataset_frame(subdir)

        broken = tmp_path / "broken.csv"
        broken.symlink_to(tmp_path / "does-not-exist.csv")
        with pytest.raises(DatasetValidationError, match="broken symlink"):
            validate_dataset_frame(broken)

        with pytest.raises(DatasetValidationError, match="Invalid dataset path"):
            validate_dataset_frame("bad\x00path.csv")

    def test_rejects_header_only_empty_csv(self, tmp_path: Path) -> None:
        p = tmp_path / "header_only.csv"
        p.write_text("timestamp,load\n", encoding="utf-8")
        with pytest.raises(DatasetValidationError, match="empty"):
            validate_dataset_frame(p)

    def test_handles_timezone_mixed_iso_timestamps_cleanly(
        self, tmp_path: Path
    ) -> None:
        # Mixed offsets (+01:00 and +02:00) representing exact 1-hour UTC intervals
        mixed_offsets = tmp_path / "mixed_tz.csv"
        mixed_offsets.write_text(
            "timestamp,load\n"
            "2026-03-29T00:00:00+01:00,10.0\n"
            "2026-03-29T01:00:00+01:00,11.0\n"
            "2026-03-29T03:00:00+02:00,12.0\n"
            "2026-03-29T04:00:00+02:00,13.0\n",
            encoding="utf-8",
        )
        report = validate_dataset_frame(mixed_offsets)
        assert report["ok"] is True
        assert report["timeColumn"] == "timestamp"
        assert report["resolutionMinutes"] == 60
        assert report["monotonic"] is True
        assert report["gapCount"] == 0
        assert report["infiniteCount"] == 0

        # Mixed naive + UTC Z timestamps
        mixed_naive_z = tmp_path / "mixed_naive_z.csv"
        mixed_naive_z.write_text(
            "recorded_time,load\n"
            "2026-01-01T00:00:00,10.0\n"
            "2026-01-01T01:00:00Z,11.0\n"
            "2026-01-01T02:00:00+00:00,12.0\n",
            encoding="utf-8",
        )
        report2 = validate_dataset_frame(mixed_naive_z)
        assert report2["ok"] is True
        assert report2["timeColumn"] == "recorded_time"
        assert report2["resolutionMinutes"] == 60

    def test_excludes_epoch_time_column_from_numeric_columns(
        self, tmp_path: Path
    ) -> None:
        p = tmp_path / "epoch.csv"
        p.write_text(
            "timestamp,load\n1704067200,10.5\n1704070800,11.5\n",
            encoding="utf-8",
        )
        report = validate_dataset_frame(p)
        assert report["timeColumn"] == "timestamp"
        assert report["numericColumns"] == ["load"]
        assert "timestamp" not in report["numericColumns"]

        # Only an epoch time column -> flags no numeric value columns
        p_only = tmp_path / "epoch_only.csv"
        p_only.write_text("timestamp\n1704067200\n1704070800\n", encoding="utf-8")
        report_only = validate_dataset_frame(p_only)
        assert report_only["numericColumns"] == []
        assert any("No numeric value columns" in w for w in report_only["warnings"])

    def test_detects_non_finite_values_and_warns(self, tmp_path: Path) -> None:
        p = tmp_path / "inf.csv"
        p.write_text(
            "timestamp,load,pv\n"
            "2026-01-01T00:00:00,10.0,inf\n"
            "2026-01-01T01:00:00,-inf,1.5\n"
            "2026-01-01T02:00:00,12.0,Infinity\n",
            encoding="utf-8",
        )
        report = validate_dataset_frame(p)
        assert report["infiniteCount"] == 3
        assert report["ok"] is False
        assert any("non-finite" in w for w in report["warnings"])

    def test_warns_on_zero_cadence_duplicate_timestamps(self, tmp_path: Path) -> None:
        p = tmp_path / "zero_cadence.csv"
        p.write_text(
            "timestamp,load\n"
            "2026-01-01T00:00:00,10.0\n"
            "2026-01-01T00:00:00,11.0\n"
            "2026-01-01T00:00:00,12.0\n",
            encoding="utf-8",
        )
        report = validate_dataset_frame(p)
        assert report["resolutionMinutes"] is None
        assert report["duplicateTimestamps"] == 2
        assert report["ok"] is False
        assert any("Zero cadence" in w for w in report["warnings"])

    def test_flags_unsorted_gaps_unparseable_and_high_nan_ratio(
        self, tmp_path: Path
    ) -> None:
        p = tmp_path / "issues.csv"
        p.write_text(
            "timestamp,load\n"
            "2026-01-01T02:00:00,10.0\n"
            "2026-01-01T00:00:00,\n"
            "2026-01-01T01:00:00,\n"
            "2026-01-01T06:00:00,\n"
            "not-a-timestamp,\n",
            encoding="utf-8",
        )
        report = validate_dataset_frame(p)
        assert report["ok"] is False
        assert report["monotonic"] is False
        assert report["gapCount"] == 1
        assert report["nanRatio"] > 0.2
        assert report["scannedRows"] == 5
        assert any("unparseable" in w for w in report["warnings"])
        assert any("not sorted ascending" in w for w in report["warnings"])
        assert any("gap(s)" in w for w in report["warnings"])
        assert any("High missing-value ratio" in w for w in report["warnings"])

        # Backwards-compatible keys are all present
        expected_keys = {
            "ok",
            "warnings",
            "timeColumn",
            "resolutionMinutes",
            "monotonic",
            "duplicateTimestamps",
            "gapCount",
            "numericColumns",
            "infiniteCount",
            "nanRatio",
            "scannedRows",
        }
        assert expected_keys.issubset(report.keys())

    def test_nan_ratio_guard_falls_back_to_zero_when_non_finite(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        p = tmp_path / "ok.csv"
        p.write_text(
            "timestamp,load\n2026-01-01T00:00:00,1.0\n2026-01-01T01:00:00,2.0\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(math, "isfinite", lambda _v: False)
        report = validate_dataset_frame(p)
        assert report["nanRatio"] == 0.0


@pytest.mark.parametrize("folder", ["new", "old"])
def test_an_upload_is_read_from_the_folder_it_is_in(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, folder: str
) -> None:
    """Files that were uploaded before they moved are still in the old folder."""
    monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "new")
    monkeypatch.setattr(environment_file_storage, "_OLD_STORAGE_ROOT", tmp_path / "old")
    stored = tmp_path / folder / "7" / "7_demand.csv"
    stored.parent.mkdir(parents=True)
    stored.write_text("timestamp,load\n2026-01-01 00:00,1\n")
    environment: Any = SimpleNamespace(
        id=7, metadata_={"uploaded_files": [{"category": "demand"}]}
    )

    found = environment_file_storage.read_environment_input_file(environment, "demand")

    assert found is not None
    assert found.content == stored.read_bytes()
