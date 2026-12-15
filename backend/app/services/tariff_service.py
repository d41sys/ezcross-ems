"""Service layer for structured tariff profiles, CSV price-strip import, and billing."""

from __future__ import annotations

import csv
import io
import math
from typing import Any, Literal, cast

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tariff_profile import TariffProfile
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.schemas.tariffs import (
    TariffBillCompareResult,
    TariffBillResult,
    TariffCountry,
    TariffCsvImportResponse,
    TariffProfileCreate,
    TariffProfileRead,
    TariffProfileUpdate,
    TariffType,
)
from app.services.calculations.tariff_structures import (
    compare_tariff_baseline_vs_controlled,
    compute_be_vreg_capacity_tariff,
    compute_dynamic_energy_bill,
    compute_nl_kwmax_and_saldering,
    compute_se_effektavgift_tariff,
)

_HOURS_PER_DAY = 24.0
_DAYS_PER_YEAR = 365.0
_CUMULATIVE_MONTH_DAYS: tuple[int, ...] = (
    31,
    59,
    90,
    120,
    151,
    181,
    212,
    243,
    273,
    304,
    334,
    365,
)

_COUNTRY_DEFAULT_IMPORT_PRICE: dict[str, float] = {
    "NL": 0.25,
    "BE": 0.28,
    "SE": 0.14,
}
_COUNTRY_DEFAULT_ENERGY_TAX: dict[str, float] = {
    "NL": 0.1316,
    "BE": 0.02,
    "SE": 0.045,
}
_COUNTRY_DEFAULT_VAT: dict[str, float] = {
    "NL": 0.21,
    "BE": 0.06,
    "SE": 0.25,
}

_IMPORT_KWH_COLUMNS: tuple[str, ...] = (
    "import_price_eur_kwh",
    "import_price_eur_per_kwh",
    "price_eur_kwh",
    "price_eur_per_kwh",
    "price",
)
_IMPORT_MWH_COLUMNS: tuple[str, ...] = (
    "price_eur_mwh",
    "import_price_eur_mwh",
    "eur_mwh",
    "spot_price_eur_mwh",
)
_EXPORT_KWH_COLUMNS: tuple[str, ...] = (
    "export_price_eur_kwh",
    "export_price_eur_per_kwh",
    "feed_in_eur_kwh",
    "feed_in_eur_per_kwh",
    "export_price",
)
_EXPORT_MWH_COLUMNS: tuple[str, ...] = (
    "export_price_eur_mwh",
    "feed_in_eur_mwh",
)
_TIMESTAMP_COLUMNS: tuple[str, ...] = (
    "timestamp",
    "datetime",
    "time",
    "date",
    "hour",
)

_MAX_CSV_ROWS = 40_000


class TariffServiceError(Exception):
    """Domain error translated to an HTTP status by the tariff endpoint layer."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# ---------------------------------------------------------------------------
# Pure CSV parsing & Time-of-Use window expansion helpers
# ---------------------------------------------------------------------------


def _parse_finite_csv_float(raw: str | None, *, row_num: int, column: str) -> float:
    if raw is None or not raw.strip():
        raise TariffServiceError(
            422, f"Missing numeric value in column '{column}' at row {row_num}"
        )
    try:
        value = float(raw.strip().replace(",", "."))
    except ValueError as exc:
        raise TariffServiceError(
            422,
            f"Invalid numeric value {raw!r} in column '{column}' at row {row_num}",
        ) from exc
    if not math.isfinite(value):
        raise TariffServiceError(
            422,
            f"Non-finite price {raw!r} in column '{column}' at row {row_num}",
        )
    return 0.0 if value == 0.0 else value


def parse_price_strip_csv(csv_content: str) -> dict[str, Any]:
    """Parse a CSV price strip into normalized EUR/kWh arrays and summary statistics.

    Accepts ``import_price_eur_kwh`` / ``price`` (EUR/kWh) or ``price_eur_mwh``
    (EUR/MWh, automatically divided by 1000) plus optional ``timestamp`` and
    ``export_price_eur_kwh`` columns.
    """
    cleaned = csv_content.lstrip("\ufeff").strip()
    if not cleaned:
        raise TariffServiceError(422, "CSV content is empty")

    first_line = cleaned.splitlines()[0]
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","

    reader = csv.DictReader(io.StringIO(cleaned), delimiter=delimiter)
    if not reader.fieldnames:
        raise TariffServiceError(422, "CSV header row is missing")

    header_map: dict[str, str] = {}
    for raw_name in reader.fieldnames:
        if raw_name is None:
            continue
        norm = raw_name.strip().lower()
        if norm and norm not in header_map:
            header_map[norm] = raw_name

    import_col: str | None = None
    price_unit: Literal["eur_per_kwh", "eur_per_mwh"] = "eur_per_kwh"
    import_scale = 1.0

    for candidate in _IMPORT_KWH_COLUMNS:
        if candidate in header_map:
            import_col = header_map[candidate]
            price_unit = "eur_per_kwh"
            import_scale = 1.0
            break
    if import_col is None:
        for candidate in _IMPORT_MWH_COLUMNS:
            if candidate in header_map:
                import_col = header_map[candidate]
                price_unit = "eur_per_mwh"
                import_scale = 1.0 / 1000.0
                break

    if import_col is None:
        raise TariffServiceError(
            422,
            "CSV must include an import price column such as "
            "'import_price_eur_kwh', 'price_eur_mwh', or 'price'",
        )

    export_col: str | None = None
    export_scale = 1.0
    for candidate in _EXPORT_KWH_COLUMNS:
        if candidate in header_map:
            export_col = header_map[candidate]
            export_scale = 1.0
            break
    if export_col is None:
        for candidate in _EXPORT_MWH_COLUMNS:
            if candidate in header_map:
                export_col = header_map[candidate]
                export_scale = 1.0 / 1000.0
                break

    ts_col: str | None = None
    for candidate in _TIMESTAMP_COLUMNS:
        if candidate in header_map:
            ts_col = header_map[candidate]
            break

    timestamps: list[str] = []
    import_prices: list[float] = []
    export_prices: list[float] = []

    for row_idx, row in enumerate(reader, start=2):
        # Skip completely empty trailing rows
        if all((v is None or not str(v).strip()) for v in row.values()):
            continue
        if len(import_prices) >= _MAX_CSV_ROWS:
            raise TariffServiceError(
                422, f"CSV exceeds maximum supported rows ({_MAX_CSV_ROWS})"
            )

        imp_val = (
            _parse_finite_csv_float(
                row.get(import_col), row_num=row_idx, column=import_col
            )
            * import_scale
        )
        import_prices.append(round(imp_val, 6))

        if ts_col is not None and row.get(ts_col) is not None and row[ts_col].strip():
            timestamps.append(row[ts_col].strip())
        else:
            timestamps.append(f"t+{len(import_prices) - 1}")

        if export_col is not None:
            exp_val = (
                _parse_finite_csv_float(
                    row.get(export_col), row_num=row_idx, column=export_col
                )
                * export_scale
            )
            export_prices.append(round(exp_val, 6))

    if not import_prices:
        raise TariffServiceError(422, "CSV contains no price rows")

    row_count = len(import_prices)
    mean_price = math.fsum(import_prices) / row_count

    return {
        "timestamps": timestamps,
        "import_prices_eur_per_kwh": import_prices,
        "export_prices_eur_per_kwh": export_prices if export_col is not None else None,
        "row_count": row_count,
        "min_price_eur_per_kwh": min(import_prices),
        "max_price_eur_per_kwh": max(import_prices),
        "mean_price_eur_per_kwh": round(mean_price, 6),
        "price_unit_detected": price_unit,
        "has_export_prices": export_col is not None,
    }


def _step_to_month(step_idx: int, dt_hours: float) -> int:
    day_of_year = int(math.floor((step_idx * dt_hours + 1e-12) / _HOURS_PER_DAY)) % 365
    for month_idx, upper_bound in enumerate(_CUMULATIVE_MONTH_DAYS, start=1):
        if day_of_year < upper_bound:
            return month_idx
    return 12


def _hour_in_window(hour: int, start_hour: int, end_hour: int) -> bool:
    if start_hour == end_hour:
        return True
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return hour >= start_hour or hour < end_hour


def _resolve_seasonal_multiplier(
    seasonal_multipliers: Any,
    month: int,
) -> float:
    if not isinstance(seasonal_multipliers, dict):
        return 1.0
    raw = seasonal_multipliers.get(str(month), seasonal_multipliers.get(month))
    if raw is None:
        if month in (12, 1, 2):
            raw = seasonal_multipliers.get("winter")
        elif month in (3, 4, 5):
            raw = seasonal_multipliers.get("spring")
        elif month in (6, 7, 8):
            raw = seasonal_multipliers.get("summer")
        else:
            raw = seasonal_multipliers.get("autumn")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        fval = float(raw)
        if math.isfinite(fval) and fval >= 0.0:
            return fval
    return 1.0


def expand_tou_price_series(
    config_json: dict[str, Any],
    n_steps: int,
    *,
    dt_hours: float = 1.0,
    month_indices: list[int] | None = None,
    default_rate: float = 0.22,
) -> list[float]:
    """Expand Time-of-Use window definitions and seasonal multipliers into a step price series."""
    if n_steps <= 0:
        raise ValueError("n_steps must be > 0")
    if dt_hours <= 0.0 or not math.isfinite(dt_hours):
        raise ValueError("dt_hours must be > 0 and finite")

    base_rate_raw = config_json.get(
        "base_rate_eur_per_kwh",
        config_json.get(
            "off_peak_rate_eur_per_kwh",
            config_json.get("import_price_eur_per_kwh", default_rate),
        ),
    )
    if (
        isinstance(base_rate_raw, (int, float))
        and not isinstance(base_rate_raw, bool)
        and math.isfinite(float(base_rate_raw))
    ):
        base_rate = float(base_rate_raw)
    else:
        base_rate = default_rate

    windows = config_json.get("windows")
    parsed_windows: list[dict[str, Any]] = []
    if isinstance(windows, list):
        for entry in windows:
            if not isinstance(entry, dict):
                continue
            start_h = entry.get("start_hour")
            end_h = entry.get("end_hour")
            rate = entry.get("rate_eur_per_kwh")
            if (
                isinstance(start_h, int)
                and not isinstance(start_h, bool)
                and isinstance(end_h, int)
                and not isinstance(end_h, bool)
                and isinstance(rate, (int, float))
                and not isinstance(rate, bool)
                and math.isfinite(float(rate))
                and 0 <= start_h <= 23
                and 0 <= end_h <= 24
            ):
                days_raw = entry.get("days_of_week")
                months_raw = entry.get("months")
                parsed_windows.append(
                    {
                        "start_hour": start_h,
                        "end_hour": end_h,
                        "rate": float(rate),
                        "days": (
                            {
                                d
                                for d in days_raw
                                if isinstance(d, int) and not isinstance(d, bool)
                            }
                            if isinstance(days_raw, list) and days_raw
                            else None
                        ),
                        "months": (
                            {
                                m
                                for m in months_raw
                                if isinstance(m, int) and not isinstance(m, bool)
                            }
                            if isinstance(months_raw, list) and months_raw
                            else None
                        ),
                    }
                )
    elif "peak_rate_eur_per_kwh" in config_json:
        peak_rate = config_json["peak_rate_eur_per_kwh"]
        peak_start = int(config_json.get("peak_start_hour", 7))
        peak_end = int(config_json.get("peak_end_hour", 22))
        if (
            isinstance(peak_rate, (int, float))
            and not isinstance(peak_rate, bool)
            and math.isfinite(float(peak_rate))
        ):
            parsed_windows.append(
                {
                    "start_hour": max(0, min(23, peak_start)),
                    "end_hour": max(0, min(24, peak_end)),
                    "rate": float(peak_rate),
                    "days": None,
                    "months": None,
                }
            )

    seasonal = config_json.get("seasonal_multipliers")
    prices: list[float] = []
    for i in range(n_steps):
        total_hours = int(math.floor(i * dt_hours + 1e-12))
        hod = total_hours % 24
        dow = (total_hours // 24) % 7
        month = (
            month_indices[i]
            if month_indices is not None
            else _step_to_month(i, dt_hours)
        )

        step_rate = base_rate
        for win in parsed_windows:
            if win["days"] is not None and dow not in win["days"]:
                continue
            if win["months"] is not None and month not in win["months"]:
                continue
            if _hour_in_window(hod, win["start_hour"], win["end_hour"]):
                step_rate = win["rate"]
                break

        mult = _resolve_seasonal_multiplier(seasonal, month)
        prices.append(round(step_rate * mult, 6))

    return prices


def _fit_series_length(series: list[float], target_length: int) -> list[float]:
    """Slice or cyclically tile a non-empty float series to match ``target_length``."""
    n = len(series)
    if n == target_length:
        return list(series)
    if n > target_length:
        return list(series[:target_length])
    return [series[i % n] for i in range(target_length)]


def _resolve_tariff_price_series(
    tariff: TariffProfile,
    n_steps: int,
    *,
    dt_hours: float,
    month_indices: list[int] | None,
) -> tuple[list[float], list[float]]:
    """Resolve aligned ``(import_prices, export_prices)`` series in EUR/kWh."""
    config = tariff.config_json or {}
    country_default_import = _COUNTRY_DEFAULT_IMPORT_PRICE.get(tariff.country, 0.25)

    raw_strip = config.get("import_prices_eur_per_kwh")
    if isinstance(raw_strip, list) and raw_strip:
        valid_strip = [
            float(v)
            for v in raw_strip
            if isinstance(v, (int, float))
            and not isinstance(v, bool)
            and math.isfinite(float(v))
        ]
        if valid_strip:
            import_prices = _fit_series_length(valid_strip, n_steps)
        else:
            import_prices = [country_default_import] * n_steps
    elif (
        tariff.tariff_type == "tou_windows"
        or "windows" in config
        or "peak_rate_eur_per_kwh" in config
    ):
        import_prices = expand_tou_price_series(
            config,
            n_steps,
            dt_hours=dt_hours,
            month_indices=month_indices,
            default_rate=country_default_import,
        )
    else:
        raw_scalar = config.get("import_price_eur_per_kwh", country_default_import)
        scalar = (
            float(raw_scalar)
            if isinstance(raw_scalar, (int, float))
            and not isinstance(raw_scalar, bool)
            and math.isfinite(float(raw_scalar))
            else country_default_import
        )
        import_prices = [scalar] * n_steps

    raw_export_strip = config.get("export_prices_eur_per_kwh")
    if isinstance(raw_export_strip, list) and raw_export_strip:
        valid_export = [
            float(v)
            for v in raw_export_strip
            if isinstance(v, (int, float))
            and not isinstance(v, bool)
            and math.isfinite(float(v))
        ]
        export_prices = (
            _fit_series_length(valid_export, n_steps)
            if valid_export
            else [float(tariff.feed_in_eur_per_kwh)] * n_steps
        )
    else:
        export_prices = [float(tariff.feed_in_eur_per_kwh)] * n_steps

    return import_prices, export_prices


def _fixed_daily_fee_eur(tariff: TariffProfile) -> float:
    config = tariff.config_json or {}
    explicit = config.get("fixed_daily_fee_eur")
    if (
        isinstance(explicit, (int, float))
        and not isinstance(explicit, bool)
        and math.isfinite(float(explicit))
        and float(explicit) >= 0.0
    ):
        return float(explicit)
    return (float(tariff.fixed_monthly_eur) * 12.0) / _DAYS_PER_YEAR


def _build_country_tariff_params(
    tariff: TariffProfile,
    import_prices: list[float],
    export_prices: list[float],
) -> dict[str, Any]:
    config = tariff.config_json or {}
    country = tariff.country
    fixed_daily_fee = _fixed_daily_fee_eur(tariff)

    params: dict[str, Any] = {
        "import_price_eur_per_kwh": import_prices,
        "export_price_eur_per_kwh": export_prices,
        "feed_in_eur_per_kwh": export_prices,
        "fixed_daily_fee_eur": fixed_daily_fee,
        "energy_tax_eur_per_kwh": float(
            config.get(
                "energy_tax_eur_per_kwh",
                _COUNTRY_DEFAULT_ENERGY_TAX.get(country, 0.0),
            )
        ),
        "vat_rate": float(
            config.get("vat_rate", _COUNTRY_DEFAULT_VAT.get(country, 0.0))
        ),
    }

    if tariff.tariff_type == "be_vreg":
        params["min_billing_peak_kw"] = float(config.get("min_billing_peak_kw", 2.5))
        params["capacity_rate_eur_per_kw_year"] = float(
            config.get(
                "capacity_rate_eur_per_kw_year",
                tariff.demand_charge_eur_per_kw
                if tariff.demand_charge_eur_per_kw > 0.0
                else 41.0,
            )
        )
    elif tariff.tariff_type == "se_effektavgift":
        params["top_k"] = int(config.get("top_k", 3))
        params["distinct_days"] = bool(config.get("distinct_days", True))
        params["off_peak_weight"] = float(config.get("off_peak_weight", 0.5))
        if "off_peak_hours" in config and isinstance(config["off_peak_hours"], list):
            params["off_peak_hours"] = config["off_peak_hours"]
        params["capacity_rate_eur_per_kw_month"] = float(
            config.get(
                "capacity_rate_eur_per_kw_month",
                tariff.demand_charge_eur_per_kw
                if tariff.demand_charge_eur_per_kw > 0.0
                else 7.0,
            )
        )
        params["min_billing_peak_kw"] = float(config.get("min_billing_peak_kw", 0.0))
    elif tariff.tariff_type == "nl_kwmax":
        params["contracted_kw"] = float(config.get("contracted_kw", 10.0))
        params["capacity_rate_eur_per_kw_year"] = float(
            config.get(
                "capacity_rate_eur_per_kw_year",
                tariff.demand_charge_eur_per_kw
                if tariff.demand_charge_eur_per_kw > 0.0
                else 38.0,
            )
        )
        params["overshoot_rate_eur_per_kw"] = float(
            config.get("overshoot_rate_eur_per_kw", 25.0)
        )
        params["overshoot_mode"] = str(config.get("overshoot_mode", "annual"))
        params["saldering_ratio"] = float(config.get("saldering_ratio", 1.0))
        params["terugleverkosten_eur_per_kwh"] = float(
            config.get("terugleverkosten_eur_per_kwh", 0.0)
        )
        params["terugleverkosten_basis"] = str(
            config.get("terugleverkosten_basis", "total_export")
        )

    return params


def _bill_dict_to_result(
    tariff: TariffProfile,
    *,
    steps: int,
    dt_hours: float,
    billed_peak_kw: float,
    bill: dict[str, Any],
    detail: dict[str, Any],
    reconciled: bool,
) -> TariffBillResult:
    return TariffBillResult(
        tariff_id=tariff.id,
        tariff_name=tariff.name,
        country=cast(TariffCountry, tariff.country),
        tariff_type=cast(TariffType, tariff.tariff_type),
        currency=tariff.currency,
        steps=steps,
        dt_hours=dt_hours,
        total_import_kwh=round(float(bill["total_import_kwh"]), 4),
        total_export_kwh=round(float(bill["total_export_kwh"]), 4),
        peak_import_kw=round(float(bill["peak_import_kw"]), 4),
        billed_peak_kw=round(float(billed_peak_kw), 4),
        energy_cost_eur=round(float(bill["energy_cost_eur"]), 4),
        capacity_peak_cost_eur=round(float(bill["capacity_peak_cost_eur"]), 4),
        fixed_cost_eur=round(float(bill["fixed_cost_eur"]), 4),
        tax_levy_eur=round(float(bill["tax_levy_eur"]), 4),
        export_revenue_eur=round(float(bill["export_revenue_eur"]), 4),
        subtotal_eur=round(float(bill["subtotal_eur"]), 4),
        vat_rate=round(float(bill["vat_rate"]), 4),
        vat_eur=round(float(bill["vat_eur"]), 4),
        total_bill_eur=round(float(bill["total_bill_eur"]), 4),
        effective_import_rate_eur_per_kwh=round(
            float(bill["effective_import_rate_eur_per_kwh"]), 6
        ),
        reconciled=reconciled,
        detail=detail,
    )


def evaluate_tariff_profile_pure(
    tariff: TariffProfile,
    *,
    import_kw: list[float],
    export_kw: list[float] | None = None,
    dt_hours: float = 1.0,
    month_indices: list[int] | None = None,
) -> TariffBillResult:
    """Evaluate a load profile against a ``TariffProfile`` via ``tariff_structures``."""
    n_steps = len(import_kw)
    exp_series = export_kw if export_kw is not None else [0.0] * n_steps
    import_prices, export_prices = _resolve_tariff_price_series(
        tariff,
        n_steps,
        dt_hours=dt_hours,
        month_indices=month_indices,
    )
    params = _build_country_tariff_params(tariff, import_prices, export_prices)

    try:
        if tariff.tariff_type == "be_vreg":
            cap_detail = compute_be_vreg_capacity_tariff(
                {
                    "import_kw": import_kw,
                    "dt_hours": dt_hours,
                    "month_indices": month_indices,
                    "min_billing_peak_kw": params["min_billing_peak_kw"],
                    "capacity_rate_eur_per_kw_year": params[
                        "capacity_rate_eur_per_kw_year"
                    ],
                }
            )
            bill = compute_dynamic_energy_bill(
                {
                    "import_kw": import_kw,
                    "export_kw": exp_series,
                    "dt_hours": dt_hours,
                    "import_price_eur_per_kwh": import_prices,
                    "export_price_eur_per_kwh": export_prices,
                    "energy_tax_eur_per_kwh": params["energy_tax_eur_per_kwh"],
                    "fixed_daily_fee_eur": params["fixed_daily_fee_eur"],
                    "capacity_peak_cost_eur": cap_detail["capacity_cost_eur"],
                    "vat_rate": params["vat_rate"],
                }
            )
            reconciled = bool(cap_detail["reconciled"]) and bool(
                bill["reconciliation"]["all_reconciled"]
            )
            return _bill_dict_to_result(
                tariff,
                steps=n_steps,
                dt_hours=dt_hours,
                billed_peak_kw=float(cap_detail["billed_peak_kw"]),
                bill=bill,
                detail=cap_detail,
                reconciled=reconciled,
            )

        if tariff.tariff_type == "se_effektavgift":
            cap_payload: dict[str, Any] = {
                "import_kw": import_kw,
                "dt_hours": dt_hours,
                "month_indices": month_indices,
                "top_k": params["top_k"],
                "distinct_days": params["distinct_days"],
                "off_peak_weight": params["off_peak_weight"],
                "capacity_rate_eur_per_kw_month": params[
                    "capacity_rate_eur_per_kw_month"
                ],
                "min_billing_peak_kw": params["min_billing_peak_kw"],
            }
            if "off_peak_hours" in params:
                cap_payload["off_peak_hours"] = params["off_peak_hours"]
            cap_detail = compute_se_effektavgift_tariff(cap_payload)
            bill = compute_dynamic_energy_bill(
                {
                    "import_kw": import_kw,
                    "export_kw": exp_series,
                    "dt_hours": dt_hours,
                    "import_price_eur_per_kwh": import_prices,
                    "export_price_eur_per_kwh": export_prices,
                    "energy_tax_eur_per_kwh": params["energy_tax_eur_per_kwh"],
                    "fixed_daily_fee_eur": params["fixed_daily_fee_eur"],
                    "capacity_peak_cost_eur": cap_detail["total_capacity_cost_eur"],
                    "vat_rate": params["vat_rate"],
                }
            )
            reconciled = bool(cap_detail["reconciled"]) and bool(
                bill["reconciliation"]["all_reconciled"]
            )
            return _bill_dict_to_result(
                tariff,
                steps=n_steps,
                dt_hours=dt_hours,
                billed_peak_kw=float(cap_detail["mean_billed_peak_kw"]),
                bill=bill,
                detail=cap_detail,
                reconciled=reconciled,
            )

        if tariff.tariff_type == "nl_kwmax":
            nl_detail = compute_nl_kwmax_and_saldering(
                {
                    "import_kw": import_kw,
                    "export_kw": exp_series,
                    "dt_hours": dt_hours,
                    "month_indices": month_indices,
                    "contracted_kw": params["contracted_kw"],
                    "capacity_rate_eur_per_kw_year": params[
                        "capacity_rate_eur_per_kw_year"
                    ],
                    "overshoot_rate_eur_per_kw": params["overshoot_rate_eur_per_kw"],
                    "overshoot_mode": params["overshoot_mode"],
                    "import_price_eur_per_kwh": import_prices,
                    "energy_tax_eur_per_kwh": params["energy_tax_eur_per_kwh"],
                    "saldering_ratio": params["saldering_ratio"],
                    "feed_in_eur_per_kwh": export_prices,
                    "terugleverkosten_eur_per_kwh": params[
                        "terugleverkosten_eur_per_kwh"
                    ],
                    "terugleverkosten_basis": params["terugleverkosten_basis"],
                }
            )
            days_covered = (n_steps * dt_hours) / _HOURS_PER_DAY
            fixed_cost_eur = params["fixed_daily_fee_eur"] * days_covered
            vat_rate = params["vat_rate"]
            energy_cost_eur = float(nl_detail["net_import_energy_cost_eur"])
            capacity_peak_cost_eur = float(nl_detail["total_capacity_cost_eur"])
            tax_levy_eur = float(nl_detail["net_energy_tax_eur"])
            export_revenue_eur = float(nl_detail["net_export_revenue_eur"])
            subtotal_eur = math.fsum(
                [
                    energy_cost_eur,
                    capacity_peak_cost_eur,
                    fixed_cost_eur,
                    tax_levy_eur,
                    -export_revenue_eur,
                ]
            )
            vat_eur = subtotal_eur * vat_rate
            total_bill_eur = subtotal_eur * (1.0 + vat_rate)
            total_imp_kwh = float(nl_detail["total_import_kwh"])
            eff_rate = total_bill_eur / total_imp_kwh if total_imp_kwh > 0.0 else 0.0
            synthetic_bill: dict[str, Any] = {
                "total_import_kwh": total_imp_kwh,
                "total_export_kwh": float(nl_detail["total_export_kwh"]),
                "peak_import_kw": float(nl_detail["peak_import_kw"]),
                "energy_cost_eur": energy_cost_eur,
                "capacity_peak_cost_eur": capacity_peak_cost_eur,
                "fixed_cost_eur": fixed_cost_eur,
                "tax_levy_eur": tax_levy_eur,
                "export_revenue_eur": export_revenue_eur,
                "subtotal_eur": subtotal_eur,
                "vat_rate": vat_rate,
                "vat_eur": vat_eur,
                "total_bill_eur": total_bill_eur,
                "effective_import_rate_eur_per_kwh": eff_rate,
            }
            return _bill_dict_to_result(
                tariff,
                steps=n_steps,
                dt_hours=dt_hours,
                billed_peak_kw=float(nl_detail["peak_import_kw"]),
                bill=synthetic_bill,
                detail=nl_detail,
                reconciled=bool(nl_detail["reconciled"]),
            )

        # tou_windows or dynamic_strip
        config = tariff.config_json or {}
        peak_kw = max(import_kw)
        capacity_cost_eur = peak_kw * float(tariff.demand_charge_eur_per_kw)
        energy_tax = float(config.get("energy_tax_eur_per_kwh", 0.0))
        vat_rate = float(config.get("vat_rate", 0.0))
        bill = compute_dynamic_energy_bill(
            {
                "import_kw": import_kw,
                "export_kw": exp_series,
                "dt_hours": dt_hours,
                "import_price_eur_per_kwh": import_prices,
                "export_price_eur_per_kwh": export_prices,
                "energy_tax_eur_per_kwh": energy_tax,
                "fixed_daily_fee_eur": _fixed_daily_fee_eur(tariff),
                "capacity_peak_cost_eur": capacity_cost_eur,
                "vat_rate": vat_rate,
            }
        )
        return _bill_dict_to_result(
            tariff,
            steps=n_steps,
            dt_hours=dt_hours,
            billed_peak_kw=peak_kw,
            bill=bill,
            detail={
                "tariff_type": tariff.tariff_type,
                "demand_charge_eur_per_kw": float(tariff.demand_charge_eur_per_kw),
                "min_import_price_eur_per_kwh": min(import_prices),
                "max_import_price_eur_per_kwh": max(import_prices),
            },
            reconciled=bool(bill["reconciliation"]["all_reconciled"]),
        )
    except ValueError as exc:
        raise TariffServiceError(422, str(exc)) from exc


# ---------------------------------------------------------------------------
# Tenant-scoped database helpers & CRUD
# ---------------------------------------------------------------------------


async def _user_workspace_ids(db: AsyncSession, user_id: int) -> list[int]:
    result = await db.execute(
        select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user_id)
    )
    return list(result.scalars().all())


async def _assert_workspace_member(
    db: AsyncSession, *, user_id: int, workspace_id: int
) -> None:
    result = await db.execute(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    if result.scalar_one_or_none() is None:
        raise TariffServiceError(403, "You are not a member of this workspace")


async def list_tariffs(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: int | None = None,
) -> list[TariffProfile]:
    """List tariff profiles accessible to ``user`` (owned or shared via workspace)."""
    if workspace_id is not None:
        await _assert_workspace_member(db, user_id=user.id, workspace_id=workspace_id)
        stmt = (
            select(TariffProfile)
            .where(TariffProfile.workspace_id == workspace_id)
            .order_by(TariffProfile.updated_at.desc(), TariffProfile.id.desc())
        )
    else:
        ws_ids = await _user_workspace_ids(db, user.id)
        if ws_ids:
            access_filter = or_(
                TariffProfile.user_id == user.id,
                TariffProfile.workspace_id.in_(ws_ids),
            )
        else:
            access_filter = TariffProfile.user_id == user.id
        stmt = (
            select(TariffProfile)
            .where(access_filter)
            .order_by(TariffProfile.updated_at.desc(), TariffProfile.id.desc())
        )

    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_tariff(
    db: AsyncSession,
    *,
    user: User,
    tariff_id: int,
) -> TariffProfile:
    """Fetch a single tariff profile with strict tenant/workspace IDOR protection."""
    result = await db.execute(
        select(TariffProfile).where(TariffProfile.id == tariff_id)
    )
    tariff = result.scalar_one_or_none()
    if tariff is None:
        raise TariffServiceError(404, "Tariff profile not found")

    if tariff.user_id == user.id:
        return tariff

    if tariff.workspace_id is not None:
        member_res = await db.execute(
            select(WorkspaceMember.id).where(
                WorkspaceMember.workspace_id == tariff.workspace_id,
                WorkspaceMember.user_id == user.id,
            )
        )
        if member_res.scalar_one_or_none() is not None:
            return tariff

    # Conceal existence on cross-tenant IDOR
    raise TariffServiceError(404, "Tariff profile not found")


async def create_tariff(
    db: AsyncSession,
    *,
    user: User,
    payload: TariffProfileCreate,
) -> TariffProfile:
    """Create and persist a structured tariff profile for ``user``."""
    if payload.workspace_id is not None:
        await _assert_workspace_member(
            db, user_id=user.id, workspace_id=payload.workspace_id
        )

    tariff = TariffProfile(
        user_id=user.id,
        workspace_id=payload.workspace_id,
        name=payload.name,
        country=payload.country,
        tariff_type=payload.tariff_type,
        currency=payload.currency,
        demand_charge_eur_per_kw=payload.demand_charge_eur_per_kw,
        fixed_monthly_eur=payload.fixed_monthly_eur,
        feed_in_eur_per_kwh=payload.feed_in_eur_per_kwh,
        config_json=dict(payload.config_json),
    )
    db.add(tariff)
    await db.commit()
    await db.refresh(tariff)
    return tariff


async def update_tariff(
    db: AsyncSession,
    *,
    user: User,
    tariff_id: int,
    payload: TariffProfileUpdate,
) -> TariffProfile:
    """Update a tenant-owned tariff profile."""
    tariff = await get_tariff(db, user=user, tariff_id=tariff_id)
    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(tariff, field, value)
    await db.commit()
    await db.refresh(tariff)
    return tariff


async def delete_tariff(
    db: AsyncSession,
    *,
    user: User,
    tariff_id: int,
) -> None:
    """Delete a tenant-owned tariff profile."""
    tariff = await get_tariff(db, user=user, tariff_id=tariff_id)
    await db.delete(tariff)
    await db.commit()


async def import_price_strip_csv(
    db: AsyncSession,
    *,
    user: User,
    name: str,
    country: TariffCountry,
    csv_content: str,
    demand_charge_eur_per_kw: float = 0.0,
    fixed_monthly_eur: float = 0.0,
    feed_in_eur_per_kwh: float = 0.07,
    workspace_id: int | None = None,
) -> TariffCsvImportResponse:
    """Parse a CSV price strip and persist it as a ``dynamic_strip`` TariffProfile."""
    if workspace_id is not None:
        await _assert_workspace_member(db, user_id=user.id, workspace_id=workspace_id)

    parsed = parse_price_strip_csv(csv_content)
    config_json: dict[str, Any] = {
        "timestamps": parsed["timestamps"],
        "import_prices_eur_per_kwh": parsed["import_prices_eur_per_kwh"],
        "row_count": parsed["row_count"],
        "price_unit_detected": parsed["price_unit_detected"],
    }
    if parsed["export_prices_eur_per_kwh"] is not None:
        config_json["export_prices_eur_per_kwh"] = parsed["export_prices_eur_per_kwh"]

    tariff = TariffProfile(
        user_id=user.id,
        workspace_id=workspace_id,
        name=name.strip(),
        country=country,
        tariff_type="dynamic_strip",
        currency="EUR",
        demand_charge_eur_per_kw=demand_charge_eur_per_kw,
        fixed_monthly_eur=fixed_monthly_eur,
        feed_in_eur_per_kwh=feed_in_eur_per_kwh,
        config_json=config_json,
    )
    db.add(tariff)
    await db.commit()
    await db.refresh(tariff)

    return TariffCsvImportResponse(
        tariff=TariffProfileRead.model_validate(tariff),
        row_count=int(parsed["row_count"]),
        min_price_eur_per_kwh=float(parsed["min_price_eur_per_kwh"]),
        max_price_eur_per_kwh=float(parsed["max_price_eur_per_kwh"]),
        mean_price_eur_per_kwh=float(parsed["mean_price_eur_per_kwh"]),
        price_unit_detected=parsed["price_unit_detected"],
        has_export_prices=bool(parsed["has_export_prices"]),
    )


async def evaluate_tariff_bill(
    db: AsyncSession,
    *,
    user: User,
    tariff_id: int,
    import_kw: list[float],
    export_kw: list[float] | None = None,
    dt_hours: float = 1.0,
    month_indices: list[int] | None = None,
) -> TariffBillResult:
    """Evaluate a load profile against a tenant-accessible tariff profile."""
    tariff = await get_tariff(db, user=user, tariff_id=tariff_id)
    return evaluate_tariff_profile_pure(
        tariff,
        import_kw=import_kw,
        export_kw=export_kw,
        dt_hours=dt_hours,
        month_indices=month_indices,
    )


async def compare_baseline_vs_controlled_bill(
    db: AsyncSession,
    *,
    user: User,
    tariff_id: int,
    baseline_import_kw: list[float],
    controlled_import_kw: list[float],
    baseline_export_kw: list[float] | None = None,
    controlled_export_kw: list[float] | None = None,
    dt_hours: float = 1.0,
    month_indices: list[int] | None = None,
) -> TariffBillCompareResult:
    """Compare baseline vs controlled load profiles under a saved tariff profile."""
    tariff = await get_tariff(db, user=user, tariff_id=tariff_id)
    n_steps = len(baseline_import_kw)
    b_exp = baseline_export_kw if baseline_export_kw is not None else [0.0] * n_steps
    c_exp = (
        controlled_export_kw if controlled_export_kw is not None else [0.0] * n_steps
    )

    if tariff.tariff_type in ("be_vreg", "se_effektavgift", "nl_kwmax"):
        import_prices, export_prices = _resolve_tariff_price_series(
            tariff,
            n_steps,
            dt_hours=dt_hours,
            month_indices=month_indices,
        )
        params = _build_country_tariff_params(tariff, import_prices, export_prices)
        country_for_type: TariffCountry = (
            "BE"
            if tariff.tariff_type == "be_vreg"
            else ("SE" if tariff.tariff_type == "se_effektavgift" else "NL")
        )
        baseline_net = [
            imp - exp for imp, exp in zip(baseline_import_kw, b_exp, strict=True)
        ]
        controlled_net = [
            imp - exp for imp, exp in zip(controlled_import_kw, c_exp, strict=True)
        ]
        try:
            cmp = compare_tariff_baseline_vs_controlled(
                {
                    "country": country_for_type,
                    "baseline_net_import_kw": baseline_net,
                    "controlled_net_import_kw": controlled_net,
                    "dt_hours": dt_hours,
                    "month_indices": month_indices,
                    "tariff_params": params,
                }
            )
        except ValueError as exc:
            raise TariffServiceError(422, str(exc)) from exc

        base_detail = cmp["baseline_tariff_detail"]
        ctrl_detail = cmp["controlled_tariff_detail"]
        base_bill = cmp["baseline_bill"]
        ctrl_bill = cmp["controlled_bill"]
        if country_for_type == "BE":
            base_billed_peak = float(base_detail["billed_peak_kw"])
            ctrl_billed_peak = float(ctrl_detail["billed_peak_kw"])
        elif country_for_type == "SE":
            base_billed_peak = float(base_detail["mean_billed_peak_kw"])
            ctrl_billed_peak = float(ctrl_detail["mean_billed_peak_kw"])
        else:
            base_billed_peak = float(base_detail["peak_import_kw"])
            ctrl_billed_peak = float(ctrl_detail["peak_import_kw"])

        baseline_res = _bill_dict_to_result(
            tariff,
            steps=n_steps,
            dt_hours=dt_hours,
            billed_peak_kw=base_billed_peak,
            bill=base_bill,
            detail=base_detail,
            reconciled=bool(cmp["reconciliation"]["baseline_reconciled"]),
        )
        controlled_res = _bill_dict_to_result(
            tariff,
            steps=n_steps,
            dt_hours=dt_hours,
            billed_peak_kw=ctrl_billed_peak,
            bill=ctrl_bill,
            detail=ctrl_detail,
            reconciled=bool(cmp["reconciliation"]["controlled_reconciled"]),
        )
        energy_cost_delta = float(base_bill["energy_cost_eur"]) - float(
            ctrl_bill["energy_cost_eur"]
        )
        feed_in_delta = float(ctrl_bill["export_revenue_eur"]) - float(
            base_bill["export_revenue_eur"]
        )
        return TariffBillCompareResult(
            tariff_id=tariff.id,
            tariff_name=tariff.name,
            country=cast(TariffCountry, tariff.country),
            tariff_type=cast(TariffType, tariff.tariff_type),
            currency=tariff.currency,
            steps=n_steps,
            dt_hours=dt_hours,
            baseline=baseline_res,
            controlled=controlled_res,
            peak_demand_reduction_kw=round(float(cmp["peak_demand_reduction_kw"]), 4),
            peak_demand_reduction_pct=round(float(cmp["peak_demand_reduction_pct"]), 4),
            billed_peak_reduction_kw=round(float(cmp["billed_peak_reduction_kw"]), 4),
            energy_cost_delta_eur=round(energy_cost_delta, 4),
            capacity_charge_savings_eur=round(
                float(cmp["capacity_charge_savings_eur"]), 4
            ),
            feed_in_delta_eur=round(feed_in_delta, 4),
            energy_arbitrage_savings_eur=round(
                float(cmp["energy_arbitrage_savings_eur"]), 4
            ),
            tax_levy_savings_eur=round(float(cmp["tax_levy_savings_eur"]), 4),
            vat_savings_eur=round(float(cmp["vat_savings_eur"]), 4),
            total_savings_eur=round(float(cmp["total_net_savings_eur"]), 4),
            total_savings_pct=round(float(cmp["total_net_savings_pct"]), 4),
            reconciled=bool(cmp["reconciliation"]["all_reconciled"]),
        )

    # tou_windows or dynamic_strip direct evaluation comparison
    baseline_res = evaluate_tariff_profile_pure(
        tariff,
        import_kw=baseline_import_kw,
        export_kw=b_exp,
        dt_hours=dt_hours,
        month_indices=month_indices,
    )
    controlled_res = evaluate_tariff_profile_pure(
        tariff,
        import_kw=controlled_import_kw,
        export_kw=c_exp,
        dt_hours=dt_hours,
        month_indices=month_indices,
    )
    peak_reduction_kw = baseline_res.peak_import_kw - controlled_res.peak_import_kw
    peak_reduction_pct = (
        (peak_reduction_kw / baseline_res.peak_import_kw) * 100.0
        if baseline_res.peak_import_kw > 0.0
        else 0.0
    )
    billed_peak_reduction_kw = (
        baseline_res.billed_peak_kw - controlled_res.billed_peak_kw
    )
    energy_cost_delta = baseline_res.energy_cost_eur - controlled_res.energy_cost_eur
    capacity_savings = (
        baseline_res.capacity_peak_cost_eur - controlled_res.capacity_peak_cost_eur
    )
    feed_in_delta = controlled_res.export_revenue_eur - baseline_res.export_revenue_eur
    energy_arbitrage_savings = energy_cost_delta + feed_in_delta
    tax_savings = baseline_res.tax_levy_eur - controlled_res.tax_levy_eur
    vat_savings = baseline_res.vat_eur - controlled_res.vat_eur
    total_savings = baseline_res.total_bill_eur - controlled_res.total_bill_eur
    total_savings_pct = (
        (total_savings / abs(baseline_res.total_bill_eur)) * 100.0
        if abs(baseline_res.total_bill_eur) > 0.0
        else 0.0
    )

    return TariffBillCompareResult(
        tariff_id=tariff.id,
        tariff_name=tariff.name,
        country=cast(TariffCountry, tariff.country),
        tariff_type=cast(TariffType, tariff.tariff_type),
        currency=tariff.currency,
        steps=n_steps,
        dt_hours=dt_hours,
        baseline=baseline_res,
        controlled=controlled_res,
        peak_demand_reduction_kw=round(peak_reduction_kw, 4),
        peak_demand_reduction_pct=round(peak_reduction_pct, 4),
        billed_peak_reduction_kw=round(billed_peak_reduction_kw, 4),
        energy_cost_delta_eur=round(energy_cost_delta, 4),
        capacity_charge_savings_eur=round(capacity_savings, 4),
        feed_in_delta_eur=round(feed_in_delta, 4),
        energy_arbitrage_savings_eur=round(energy_arbitrage_savings, 4),
        tax_levy_savings_eur=round(tax_savings, 4),
        vat_savings_eur=round(vat_savings, 4),
        total_savings_eur=round(total_savings, 4),
        total_savings_pct=round(total_savings_pct, 4),
        reconciled=baseline_res.reconciled and controlled_res.reconciled,
    )
