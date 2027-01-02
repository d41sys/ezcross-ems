"""CSV parser for TROEF-format demand profiles and PV generation data.

Pure service — NO database dependency. Takes raw file bytes,
returns structured parse results (Pydantic models).
"""

import csv
import io
import math
import re
from bisect import bisect_left
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field


class CSVParseResult(BaseModel):
    """Result of CSV parsing."""

    values: list[float] = Field(
        description="Parsed kW values (hourly up to 8760, or native 15-min up to 35040)"
    )
    resolution_minutes: int = Field(description="Minutes between two rows of the file")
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
_DEMAND_NAMES = {
    "demand",
    "electricity_demand",
    "load",
    "consumption",
    "electricity_consumption",
    "power",
    "kw",
    "value",
}
_PV_NAMES = {
    "pv",
    "solar",
    "generation",
    "pv_generation",
    "solar_generation",
    "production",
    "pv_production",
    "power",
    "kw",
    "value",
}
# These say that it is the value, not of what: another name goes before them.
_GENERIC_NAMES = {"power", "kw", "value"}
_ROW_NUMBER_NAMES = {"", "hour", "index", "id", "row", "step", "unnamed:_0"}
_UNIT = re.compile(r"[_-]*[\[(]?(kwh/h|kwh|kw)[\])]?$")

_HOURS_PER_YEAR = 8760
_SUB_HOURLY_MINUTES = (1, 5, 10, 15, 20, 30)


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
    names = [_normalise(h) for h in headers]
    plain = [_UNIT.sub("", name) for name in names]
    for wanted in (candidates - _GENERIC_NAMES, candidates & _GENERIC_NAMES):
        for idx, (name, without_unit) in enumerate(zip(names, plain, strict=True)):
            if name in wanted or without_unit in wanted:
                return idx
    return None


def _numeric_columns(headers: list[str], rows: list[list[str]]) -> list[int]:
    """The columns whose sampled cells are finite numbers."""
    found: list[int] = []
    for idx in range(len(headers)):
        cells = [row[idx] for row in rows[:10] if idx < len(row)]
        try:
            numbers = [float(cell.replace(",", ".").strip()) for cell in cells]
        except ValueError:
            continue
        if numbers and all(math.isfinite(number) for number in numbers):
            found.append(idx)
    return found


def _find_numeric_column(headers: list[str], rows: list[list[str]]) -> int | None:
    """The only column with numbers, next to one that counts the rows.

    With more of them it is not known which one is meant, and a guess would be stored as
    if it were right.
    """
    columns = _numeric_columns(headers, rows)
    if len(columns) > 1:
        columns = [idx for idx in columns if not _counts_rows(headers, rows, idx)]
    if len(columns) > 1:
        names = ", ".join(headers[idx] for idx in columns)
        raise ValueError(
            f"Several columns have numbers: {names}. Give the one to use a name that is "
            "recognised, such as demand_kw or pv_kw"
        )
    return columns[0] if columns else None


def _counts_rows(headers: list[str], rows: list[list[str]], idx: int) -> bool:
    if headers[idx] in _ROW_NUMBER_NAMES:
        return True
    numbers = [
        float(row[idx].replace(",", ".").strip()) for row in rows[:10] if idx < len(row)
    ]
    return len(numbers) > 2 and all(
        later - earlier == 1.0
        for earlier, later in zip(numbers, numbers[1:], strict=False)
    )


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
    """Minutes between two rows, from the median of the first gaps.

    Raises when there is less than about one row per hour.
    """
    normalised = [_to_naive_utc(ts) for ts in timestamps[:21]]
    gaps = sorted(
        gap
        for earlier, later in zip(normalised, normalised[1:], strict=False)
        if (gap := (later - earlier).total_seconds() / 60.0) > 0
    )
    if not gaps:
        return 60
    median_gap = gaps[len(gaps) // 2]
    if median_gap > 90:
        raise ValueError(
            f"The rows are {median_gap:g} minutes apart. At least one row per hour is needed"
        )
    return min(
        (*_SUB_HOURLY_MINUTES, 60), key=lambda minutes: abs(minutes - median_gap)
    )


def _in_time_order(
    values: list[float], timestamps: list[datetime]
) -> tuple[list[float], list[datetime]]:
    """The rows from the first moment to the last.

    An hour back is the clock that changes: those rows are in order already.
    """
    hour = timedelta(hours=1)
    if all(
        later >= earlier - hour
        for earlier, later in zip(timestamps, timestamps[1:], strict=False)
    ) and (timestamps[-1] >= timestamps[0]):
        return values, timestamps
    order = sorted(range(len(values)), key=timestamps.__getitem__)
    return [values[i] for i in order], [timestamps[i] for i in order]


def _from_new_year(
    values: list[float], timestamps: list[datetime]
) -> tuple[list[float], bool]:
    """A year of values from 1 January, for a file that starts in another month.

    Everything that reads a profile takes its first value as the first hour of the year.
    """
    first = timestamps[0]
    # A file in local time can start in the last hours of December in UTC.
    if (first + timedelta(days=1)).timetuple().tm_yday <= 2:
        return values, False
    new_year = datetime(first.year + 1, 1, 1)
    start = bisect_left(timestamps, new_year)
    return values[start:] + values[:start], True


def _resample_to_hourly(values: list[float], rows_per_hour: int) -> list[float]:
    """Average the rows of each hour into one value."""
    hourly: list[float] = []
    for i in range(0, len(values), rows_per_hour):
        valid = [v for v in values[i : i + rows_per_hour] if math.isfinite(v)]
        hourly.append(math.fsum(valid) / len(valid) if valid else 0.0)
    return hourly


# fromisoformat wants leading zeros; strptime also reads "2025-7-1 0:00".
_TIMESTAMP_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
)


def _parse_iso(raw: str) -> datetime:
    cleaned = raw.strip().strip('"').strip("'")
    if cleaned.endswith(("Z", "z")):
        cleaned = f"{cleaned[:-1]}+00:00"
    return _to_naive_utc(datetime.fromisoformat(cleaned))


def _parse_as(fmt: str) -> Callable[[str], datetime]:
    return lambda raw: datetime.strptime(raw.strip().strip('"').strip("'"), fmt)


def _parse_timestamp(raw: str) -> datetime | None:
    """Parse ISO-8601 (including UTC/offset & fractional seconds) and common formats."""
    parsed = parse_timestamps([raw])
    return parsed[0] if parsed else None


def parse_timestamps(cells: list[str]) -> list[datetime]:
    """The time of every row, or nothing when they are not all written in one known way.

    Day and month are told apart by the whole column: 01/02 alone could be either.
    """
    for parse in _timestamp_parsers():
        try:
            return [parse(cell) for cell in cells]
        except ValueError:
            continue
    return []


def _timestamp_parsers() -> tuple[Callable[[str], datetime], ...]:
    return (_parse_iso, *(_parse_as(fmt) for fmt in _TIMESTAMP_FORMATS))


def _read_times(cells: list[str]) -> tuple[list[datetime], str | None]:
    """The times of a column, and what to tell when not every cell could be read.

    A row whose time cannot be read stays with the row before it.
    """
    times = parse_timestamps(cells)
    if times or not cells:
        return times, None

    def try_all(parse: Callable[[str], datetime]) -> list[datetime | None]:
        found: list[datetime | None] = []
        for cell in cells:
            try:
                found.append(parse(cell))
            except ValueError:
                found.append(None)
        return found

    best = max(
        (try_all(parse) for parse in _timestamp_parsers()),
        key=lambda found: sum(time is not None for time in found),
    )
    unread = [row for row, time in enumerate(best) if time is None]
    first = f"row {unread[0] + 1}: {cells[unread[0]]!r}"
    if len(unread) * 2 >= len(cells):
        return [], (
            f"The times in this file could not be read ({first}). "
            "Its rows were taken in the order of the file."
        )
    last = next(time for time in best if time is not None)
    for time in best:
        last = time or last
        times.append(last)
    return times, (
        f"{len(unread)} rows have a time that could not be read (first {first}). "
        "They were kept after the row before."
    )


# ---------------------------------------------------------------------------
# Core CSV reading
# ---------------------------------------------------------------------------


def _is_number(cell: str) -> bool:
    try:
        float(cell.replace(",", ".").strip())
    except ValueError:
        return False
    return True


def _read_csv(
    file_content: bytes,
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

    # Numbers under a number or a time are data. A file of values can come without names.
    # Non-finite literals (inf, nan, 1e500) count as numbers, so that validation rejects
    # them instead of dropping the first row.
    first_row = non_empty_rows[0]
    has_header = not (
        _is_number(first_row[0])
        or (
            _parse_timestamp(first_row[0]) is not None
            and any(_is_number(cell) for cell in first_row[1:])
        )
    )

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

    # Find timestamp column. Without names it is the first one, if that has times.
    ts_col = next(
        (idx for idx, name in enumerate(headers) if name in _TIMESTAMP_NAMES), None
    )
    if ts_col is None and value_col != 0 and not _is_number(data_rows[0][0]):
        ts_col = 0

    # Parse values and timestamps
    values: list[float] = []
    times: list[str] = []

    for row_idx, row in enumerate(data_rows):
        if value_col >= len(row):
            warnings.append(f"Row {row_idx + 1}: missing value column, skipping")
            continue

        val = _parse_value(row[value_col])
        values.append(val)

        if ts_col is not None and ts_col < len(row):
            times.append(row[ts_col])

    timestamps, unread = _read_times(times if len(times) == len(values) else [])
    if unread:
        warnings.append(unread)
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
    headers, data_rows, _delim = _read_csv(file_content)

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
    if timestamps:
        values, timestamps = _in_time_order(values, timestamps)
        resolution = _detect_resolution(timestamps)
        rows_per_hour = 60 // resolution
        if expected_hours >= _HOURS_PER_YEAR <= len(values) // rows_per_hour:
            values, moved = _from_new_year(values, timestamps)
            if moved:
                warnings.append(
                    f"The file starts on {timestamps[0]:%-d %B %Y}. Its values were put in "
                    "the order of a calendar year, from 1 January."
                )
    else:
        resolution = _guess_resolution(len(values), expected_hours)

    if resolution == 60 or (resolution == 15 and preserve_resolution):
        output_resolution = resolution
    else:
        warnings.append(
            f"Detected {resolution}-min resolution ({raw_row_count} rows). "
            f"Resampling to hourly by averaging groups of {60 // resolution}."
        )
        values = _resample_to_hourly(values, 60 // resolution)
        output_resolution = 60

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
