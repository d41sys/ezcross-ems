"""CSV parser for TROEF-format demand profiles and PV generation data.

Pure service — NO database dependency. Takes raw file bytes,
returns structured parse results (Pydantic models).
"""

import csv
import io
import math
from datetime import UTC, datetime

from pydantic import BaseModel, Field


class CSVParseResult(BaseModel):
    """Result of CSV parsing."""

    values: list[float] = Field(
        description="Parsed kW values (hourly up to 8760, or native 15-min up to 35040)"
    )
    resolution_minutes: int = Field(description="Detected input resolution: 15 or 60")
    output_resolution_minutes: int = Field(
        default=60,
        description="Resolution of returned values: 15 when preserved, 60 otherwise",
    )
    row_count: int = Field(description="Number of raw rows parsed")
    preview: list[dict[str, object]] = Field(description="First 24 rows for UI preview")
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Column name detection helpers
# ---------------------------------------------------------------------------

_TIMESTAMP_NAMES = {"timestamp", "time", "datetime", "date", "date_time", "dt"}
_DEMAND_NAMES = {"demand", "kw", "power", "load", "consumption", "demand_kw", "value"}
_PV_NAMES = {
    "generation",
    "pv",
    "solar",
    "pv_kw",
    "generation_kw",
    "power",
    "kw",
    "value",
}


def _normalise(name: str) -> str:
    """Lower-case, strip UTF-8 BOM, whitespace, and surrounding quotes."""
    return (
        name.lstrip("\ufeff")
        .strip()
        .strip('"')
        .strip("'")
        .lstrip("\ufeff")
        .strip()
        .lower()
        .replace(" ", "_")
    )


def _detect_delimiter(sample: str) -> str:
    """Detect CSV delimiter: semicolon or comma."""
    # Count occurrences in first few lines
    semicolons = sample.count(";")
    commas = sample.count(",")
    return ";" if semicolons > commas else ","


def _find_column(headers: list[str], candidates: set[str]) -> int | None:
    """Return the index of the first header that matches a candidate name."""
    for idx, h in enumerate(headers):
        if _normalise(h) in candidates:
            return idx
    return None


def _find_numeric_column(headers: list[str], rows: list[list[str]]) -> int | None:
    """Find the first column whose sampled cells are finite numbers."""
    sample_rows = rows[:10]
    if not sample_rows:
        return None
    for idx in range(len(headers)):
        parsed_count = 0
        valid_column = True
        for row in sample_rows:
            if idx >= len(row):
                continue
            cell = row[idx].replace(",", ".").strip()
            if not cell:
                valid_column = False
                break
            try:
                val = float(cell)
            except ValueError:
                valid_column = False
                break
            if not math.isfinite(val):
                valid_column = False
                break
            parsed_count += 1
        if valid_column and parsed_count > 0:
            return idx
    return None


def _parse_value(raw: str) -> float:
    """Parse a numeric string, handling comma-as-decimal.

    Returns ``NaN`` for explicit missing markers (empty, ``nan``, ``null``,
    ``none``) so callers can report missing-value counts, and raises
    ``ValueError`` for non-finite values such as ``inf`` or ``-inf``.
    """
    cleaned = raw.strip().replace(",", ".")
    if cleaned == "" or cleaned.lower() in ("nan", "null", "none"):
        return float("nan")
    val = float(cleaned)
    if not math.isfinite(val):
        raise ValueError(f"Non-finite numeric value: {raw!r}")
    return val


def _to_naive_utc(dt: datetime) -> datetime:
    """Normalize tz-aware datetimes to naive UTC for uniform comparisons."""
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def _detect_resolution(timestamps: list[datetime]) -> int:
    """Detect if data is 15-min (returns 15) or hourly (returns 60).

    Checks median gap between first consecutive timestamps.
    """
    if len(timestamps) < 2:
        return 60

    normalised = [_to_naive_utc(ts) for ts in timestamps[:21]]

    # Sample up to 20 gaps
    gaps_minutes: list[float] = []
    for i in range(len(normalised) - 1):
        delta = (normalised[i + 1] - normalised[i]).total_seconds() / 60.0
        if delta > 0:
            gaps_minutes.append(delta)

    if not gaps_minutes:
        return 60

    median_gap = sorted(gaps_minutes)[len(gaps_minutes) // 2]

    if median_gap <= 20:  # 15-min data (allow some tolerance)
        return 15
    return 60


def _resample_15min_to_hourly(values: list[float]) -> list[float]:
    """Average every 4 consecutive 15-min values into 1 hourly value."""
    hourly: list[float] = []
    for i in range(0, len(values), 4):
        chunk = values[i : i + 4]
        valid = [v for v in chunk if math.isfinite(v)]
        if valid:
            hourly.append(math.fsum(valid) / len(valid))
        else:
            hourly.append(0.0)
    return hourly


def _parse_timestamp(raw: str) -> datetime | None:
    """Parse ISO-8601 (including UTC/offset & fractional seconds) and common formats."""
    cleaned = raw.strip().strip('"').strip("'")
    if not cleaned:
        return None

    iso_candidate = f"{cleaned[:-1]}+00:00" if cleaned.endswith(("Z", "z")) else cleaned
    try:
        return _to_naive_utc(datetime.fromisoformat(iso_candidate))
    except ValueError:
        pass

    formats = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%m/%d/%Y %H:%M:%S",
        "%m/%d/%Y %H:%M",
        "%Y-%m-%d",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Core CSV reading
# ---------------------------------------------------------------------------


def _read_csv(
    file_content: bytes,
    value_candidates: set[str],
) -> tuple[list[str], list[list[str]], str]:
    """Read CSV bytes, auto-detect delimiter, return (headers, rows, delimiter)."""
    if not file_content:
        raise ValueError("CSV file is empty")
    if b"\x00" in file_content:
        raise ValueError("CSV file contains NUL bytes and cannot be parsed")

    try:
        text = file_content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV file is not valid UTF-8 text") from exc

    text = text.lstrip("\ufeff")
    if not text.strip():
        raise ValueError("CSV file is empty")

    delimiter = _detect_delimiter(text)

    try:
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        all_rows = list(reader)
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV content: {exc}") from exc

    non_empty_rows = [r for r in all_rows if any(cell.strip() for cell in r)]
    if not non_empty_rows:
        raise ValueError("CSV file is empty")

    # Determine if first row is a header
    first_row = non_empty_rows[0]
    has_header = False
    for cell in first_row:
        norm = _normalise(cell)
        if norm in _TIMESTAMP_NAMES | value_candidates | {"hour", "index"}:
            has_header = True
            break

    # Also treat as header if first row has a non-numeric first value.
    # Non-finite float literals (inf, -inf, Infinity, nan, 1e500) parse via float()
    # and remain in data_rows so validation rejects them instead of dropping row 0.
    if not has_header:
        try:
            float(first_row[0].replace(",", ".").strip())
        except ValueError:
            has_header = True

    if has_header:
        headers = [_normalise(h) for h in first_row]
        data_rows = non_empty_rows[1:]
    else:
        headers = [f"col_{i}" for i in range(len(first_row))]
        data_rows = non_empty_rows

    return headers, data_rows, delimiter


def _extract_values(
    headers: list[str],
    data_rows: list[list[str]],
    value_candidates: set[str],
) -> tuple[list[float], list[datetime], int, list[str]]:
    """Extract numeric values and timestamps from parsed CSV rows.

    Returns (values, timestamps, value_col_idx, warnings).
    """
    warnings: list[str] = []

    # Find value column
    value_col = _find_column(headers, value_candidates)
    if value_col is None:
        value_col = _find_numeric_column(headers, data_rows)
    if value_col is None:
        raise ValueError(
            f"Could not detect a value column. Headers found: {headers}. "
            f"Expected one of: {sorted(value_candidates)}"
        )

    # Find timestamp column
    ts_col = _find_column(headers, _TIMESTAMP_NAMES)

    # Parse values and timestamps
    values: list[float] = []
    timestamps: list[datetime] = []

    for row_idx, row in enumerate(data_rows):
        if value_col >= len(row):
            warnings.append(f"Row {row_idx + 1}: missing value column, skipping")
            continue

        val = _parse_value(row[value_col])
        values.append(val)

        if ts_col is not None and ts_col < len(row):
            ts = _parse_timestamp(row[ts_col])
            if ts is not None:
                timestamps.append(ts)

    return values, timestamps, value_col, warnings


def _build_preview(
    headers: list[str],
    data_rows: list[list[str]],
    count: int = 24,
) -> list[dict[str, object]]:
    """Build a preview of the first N rows as list of dicts."""
    preview: list[dict[str, object]] = []
    for row in data_rows[:count]:
        row_dict: dict[str, object] = {}
        for idx, header in enumerate(headers):
            if idx < len(row):
                row_dict[header] = row[idx].strip()
            else:
                row_dict[header] = ""
        preview.append(row_dict)
    return preview


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _parse_series_csv(
    file_content: bytes,
    *,
    value_candidates: set[str],
    series_label: str,
    non_negative_label: str,
    expected_hours: int,
    preserve_resolution: bool,
) -> CSVParseResult:
    """Shared validation and parsing pipeline for demand and PV CSV profiles."""
    headers, data_rows, _delim = _read_csv(file_content, value_candidates)

    if not data_rows:
        raise ValueError("CSV contains no data rows")

    values, timestamps, _val_col, warnings = _extract_values(
        headers, data_rows, value_candidates
    )

    if not values:
        raise ValueError(f"CSV contains no valid numeric values in {series_label} data")

    # Check for NaN values
    nan_count = sum(1 for v in values if math.isnan(v))
    if nan_count > 0:
        raise ValueError(
            f"Found {nan_count} NaN/empty values in {series_label} data. "
            "All values must be numeric."
        )

    # Defense-in-depth check against any non-finite values
    non_finite_count = sum(1 for v in values if not math.isfinite(v))
    if non_finite_count > 0:
        raise ValueError(
            f"Found {non_finite_count} non-finite values in {series_label} data. "
            "All values must be finite numbers."
        )

    # Check for negative values
    neg_count = sum(1 for v in values if v < 0)
    if neg_count > 0:
        raise ValueError(
            f"Found {neg_count} negative values in {series_label} data. "
            f"{non_negative_label} values must be non-negative."
        )

    raw_row_count = len(values)

    # Detect resolution and optionally preserve native 15-min MTU cadence
    resolution = (
        _detect_resolution(timestamps)
        if timestamps
        else _guess_resolution(len(values), expected_hours)
    )

    if resolution == 15 and not preserve_resolution:
        warnings.append(
            f"Detected 15-min resolution ({raw_row_count} rows). "
            "Resampling to hourly by averaging groups of 4."
        )
        values = _resample_15min_to_hourly(values)
        output_resolution = 60
    else:
        output_resolution = resolution

    expected_steps = expected_hours * 4 if output_resolution == 15 else expected_hours
    unit_label = "15-min" if output_resolution == 15 else "hourly"

    # Validate row count
    if len(values) > expected_steps:
        warnings.append(
            f"Data has {len(values)} {unit_label} values, expected {expected_steps}. "
            "Truncating to expected length."
        )
        values = values[:expected_steps]
    elif len(values) < expected_steps:
        warnings.append(
            f"Data has {len(values)} {unit_label} values, expected {expected_steps}. "
            "Consider providing a full year of data."
        )

    preview = _build_preview(headers, data_rows, count=24)

    return CSVParseResult(
        values=values,
        resolution_minutes=resolution,
        output_resolution_minutes=output_resolution,
        row_count=raw_row_count,
        preview=preview,
        warnings=warnings,
    )


def parse_demand_csv(
    file_content: bytes,
    expected_hours: int = 8760,
    preserve_resolution: bool = False,
) -> CSVParseResult:
    """Parse a demand profile CSV (TROEF format).

    TROEF format: CSV with columns like 'timestamp,demand_kW' or just hourly values.
    Supports 15-min MTU resolution (preserved when ``preserve_resolution=True``,
    otherwise resampled to 1h by averaging) or 1h resolution.
    Validates: no NaN/non-finite values, no negative values, correct row count.
    """
    return _parse_series_csv(
        file_content,
        value_candidates=_DEMAND_NAMES,
        series_label="demand",
        non_negative_label="Demand",
        expected_hours=expected_hours,
        preserve_resolution=preserve_resolution,
    )


def parse_pv_generation_csv(
    file_content: bytes,
    expected_hours: int = 8760,
    preserve_resolution: bool = False,
) -> CSVParseResult:
    """Parse PV generation CSV. Similar to demand but allows zero values."""
    return _parse_series_csv(
        file_content,
        value_candidates=_PV_NAMES,
        series_label="PV generation",
        non_negative_label="Generation",
        expected_hours=expected_hours,
        preserve_resolution=preserve_resolution,
    )


def _guess_resolution(row_count: int, expected_hours: int) -> int:
    """Guess resolution from row count when no timestamps are available.

    If row count is close to 4× expected hours → 15-min data.
    Otherwise assume hourly.
    """
    expected_15min = expected_hours * 4
    # Allow 5% tolerance
    if abs(row_count - expected_15min) / max(expected_15min, 1) < 0.05:
        return 15
    return 60
