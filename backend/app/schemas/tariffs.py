"""Pydantic v2 schemas for structured tariff profiles, CSV import, and billing."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TariffCountry = Literal["NL", "SE", "BE"]
TariffType = Literal[
    "tou_windows",
    "dynamic_strip",
    "be_vreg",
    "se_effektavgift",
    "nl_kwmax",
]


def _check_finite_number(value: Any, *, field_name: str) -> Any:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a finite number, not bool")
    if isinstance(value, (int, float)):
        fval = float(value)
        if not math.isfinite(fval):
            raise ValueError(f"{field_name} must be finite")
        return 0.0 if fval == 0.0 else fval
    return value


def _check_non_negative_series(values: Any, *, field_name: str) -> Any:
    if not isinstance(values, list):
        return values
    cleaned: list[float] = []
    for idx, item in enumerate(values):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{field_name}[{idx}] must be a finite number")
        fval = float(item)
        if not math.isfinite(fval):
            raise ValueError(f"{field_name}[{idx}] must be finite")
        if fval < 0.0:
            raise ValueError(f"{field_name}[{idx}] must be >= 0.0")
        cleaned.append(0.0 if fval == 0.0 else fval)
    return cleaned


class TariffProfileCreate(BaseModel):
    """Payload to create a persisted structured tariff profile."""

    name: str = Field(..., min_length=1, max_length=150)
    country: TariffCountry = "NL"
    tariff_type: TariffType = "tou_windows"
    currency: str = Field(default="EUR", min_length=1, max_length=8)
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    fixed_monthly_eur: float = Field(default=0.0, ge=0.0)
    feed_in_eur_per_kwh: float = Field(default=0.07)
    workspace_id: int | None = Field(default=None, gt=0)
    config_json: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", "currency")
    @classmethod
    def _strip_non_empty(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Value must not be blank")
        return stripped

    @field_validator(
        "demand_charge_eur_per_kw",
        "fixed_monthly_eur",
        "feed_in_eur_per_kwh",
        mode="before",
    )
    @classmethod
    def _validate_floats(cls, v: Any) -> Any:
        return _check_finite_number(v, field_name="tariff rate")


class TariffProfileUpdate(BaseModel):
    """Partial update payload for a structured tariff profile."""

    name: str | None = Field(default=None, min_length=1, max_length=150)
    country: TariffCountry | None = None
    tariff_type: TariffType | None = None
    currency: str | None = Field(default=None, min_length=1, max_length=8)
    demand_charge_eur_per_kw: float | None = Field(default=None, ge=0.0)
    fixed_monthly_eur: float | None = Field(default=None, ge=0.0)
    feed_in_eur_per_kwh: float | None = None
    config_json: dict[str, Any] | None = None

    @field_validator("name", "currency")
    @classmethod
    def _strip_optional_non_empty(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = v.strip()
        if not stripped:
            raise ValueError("Value must not be blank")
        return stripped

    @field_validator(
        "demand_charge_eur_per_kw",
        "fixed_monthly_eur",
        "feed_in_eur_per_kwh",
        mode="before",
    )
    @classmethod
    def _validate_optional_floats(cls, v: Any) -> Any:
        if v is None:
            return None
        return _check_finite_number(v, field_name="tariff rate")


class TariffProfileRead(BaseModel):
    """Serialized structured tariff profile."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    workspace_id: int | None
    name: str
    country: TariffCountry
    tariff_type: TariffType
    currency: str
    demand_charge_eur_per_kw: float
    fixed_monthly_eur: float
    feed_in_eur_per_kwh: float
    config_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class TariffCsvImportRequest(BaseModel):
    """JSON payload for importing a CSV price strip as a dynamic tariff profile."""

    name: str = Field(..., min_length=1, max_length=150)
    country: TariffCountry = "NL"
    csv_content: str = Field(..., min_length=1)
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    fixed_monthly_eur: float = Field(default=0.0, ge=0.0)
    feed_in_eur_per_kwh: float = Field(default=0.07)
    workspace_id: int | None = Field(default=None, gt=0)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped

    @field_validator(
        "demand_charge_eur_per_kw",
        "fixed_monthly_eur",
        "feed_in_eur_per_kwh",
        mode="before",
    )
    @classmethod
    def _validate_rates(cls, v: Any) -> Any:
        return _check_finite_number(v, field_name="tariff rate")


class TariffCsvImportResponse(BaseModel):
    """Response returned after importing a CSV price strip."""

    tariff: TariffProfileRead
    row_count: int
    min_price_eur_per_kwh: float
    max_price_eur_per_kwh: float
    mean_price_eur_per_kwh: float
    price_unit_detected: Literal["eur_per_kwh", "eur_per_mwh"]
    has_export_prices: bool


class TariffBillEvaluateRequest(BaseModel):
    """Evaluate a single import/export load profile against a saved tariff."""

    import_kw: list[float] = Field(..., min_length=1)
    export_kw: list[float] | None = None
    dt_hours: float = Field(default=1.0, gt=0.0)
    month_indices: list[int] | None = None

    @field_validator("dt_hours", mode="before")
    @classmethod
    def _validate_dt(cls, v: Any) -> Any:
        return _check_finite_number(v, field_name="dt_hours")

    @field_validator("import_kw", mode="before")
    @classmethod
    def _validate_import_kw(cls, v: Any) -> Any:
        return _check_non_negative_series(v, field_name="import_kw")

    @field_validator("export_kw", mode="before")
    @classmethod
    def _validate_export_kw(cls, v: Any) -> Any:
        if v is None:
            return None
        return _check_non_negative_series(v, field_name="export_kw")

    @model_validator(mode="after")
    def _validate_aligned_lengths(self) -> TariffBillEvaluateRequest:
        n = len(self.import_kw)
        if self.export_kw is not None and len(self.export_kw) != n:
            raise ValueError(
                f"export_kw length ({len(self.export_kw)}) must equal import_kw length ({n})"
            )
        if self.month_indices is not None:
            if len(self.month_indices) != n:
                raise ValueError(
                    f"month_indices length ({len(self.month_indices)}) must equal import_kw length ({n})"
                )
            for idx, m in enumerate(self.month_indices):
                if isinstance(m, bool) or not (1 <= m <= 12):
                    raise ValueError(
                        f"month_indices[{idx}] must be an integer in 1..12"
                    )
        return self


class TariffBillResult(BaseModel):
    """Structured billing breakdown for a single load profile."""

    tariff_id: int
    tariff_name: str
    country: TariffCountry
    tariff_type: TariffType
    currency: str
    steps: int
    dt_hours: float
    total_import_kwh: float
    total_export_kwh: float
    peak_import_kw: float
    billed_peak_kw: float
    energy_cost_eur: float
    capacity_peak_cost_eur: float
    fixed_cost_eur: float
    tax_levy_eur: float
    export_revenue_eur: float
    subtotal_eur: float
    vat_rate: float
    vat_eur: float
    total_bill_eur: float
    effective_import_rate_eur_per_kwh: float
    reconciled: bool
    detail: dict[str, Any] = Field(default_factory=dict)


class TariffBillCompareRequest(BaseModel):
    """Compare baseline vs controlled/peak-shaved load profiles under a saved tariff."""

    baseline_import_kw: list[float] = Field(..., min_length=1)
    controlled_import_kw: list[float] = Field(..., min_length=1)
    baseline_export_kw: list[float] | None = None
    controlled_export_kw: list[float] | None = None
    dt_hours: float = Field(default=1.0, gt=0.0)
    month_indices: list[int] | None = None

    @field_validator("dt_hours", mode="before")
    @classmethod
    def _validate_dt(cls, v: Any) -> Any:
        return _check_finite_number(v, field_name="dt_hours")

    @field_validator("baseline_import_kw", mode="before")
    @classmethod
    def _validate_baseline_import(cls, v: Any) -> Any:
        return _check_non_negative_series(v, field_name="baseline_import_kw")

    @field_validator("controlled_import_kw", mode="before")
    @classmethod
    def _validate_controlled_import(cls, v: Any) -> Any:
        return _check_non_negative_series(v, field_name="controlled_import_kw")

    @field_validator("baseline_export_kw", mode="before")
    @classmethod
    def _validate_baseline_export(cls, v: Any) -> Any:
        if v is None:
            return None
        return _check_non_negative_series(v, field_name="baseline_export_kw")

    @field_validator("controlled_export_kw", mode="before")
    @classmethod
    def _validate_controlled_export(cls, v: Any) -> Any:
        if v is None:
            return None
        return _check_non_negative_series(v, field_name="controlled_export_kw")

    @model_validator(mode="after")
    def _validate_aligned_lengths(self) -> TariffBillCompareRequest:
        n = len(self.baseline_import_kw)
        if len(self.controlled_import_kw) != n:
            raise ValueError(
                f"controlled_import_kw length ({len(self.controlled_import_kw)}) "
                f"must equal baseline_import_kw length ({n})"
            )
        if self.baseline_export_kw is not None and len(self.baseline_export_kw) != n:
            raise ValueError(
                f"baseline_export_kw length ({len(self.baseline_export_kw)}) "
                f"must equal baseline_import_kw length ({n})"
            )
        if (
            self.controlled_export_kw is not None
            and len(self.controlled_export_kw) != n
        ):
            raise ValueError(
                f"controlled_export_kw length ({len(self.controlled_export_kw)}) "
                f"must equal baseline_import_kw length ({n})"
            )
        if self.month_indices is not None:
            if len(self.month_indices) != n:
                raise ValueError(
                    f"month_indices length ({len(self.month_indices)}) must equal "
                    f"baseline_import_kw length ({n})"
                )
            for idx, m in enumerate(self.month_indices):
                if isinstance(m, bool) or not (1 <= m <= 12):
                    raise ValueError(
                        f"month_indices[{idx}] must be an integer in 1..12"
                    )
        return self


class TariffBillCompareResult(BaseModel):
    """Baseline vs controlled billing comparison with itemized delta savings."""

    tariff_id: int
    tariff_name: str
    country: TariffCountry
    tariff_type: TariffType
    currency: str
    steps: int
    dt_hours: float
    baseline: TariffBillResult
    controlled: TariffBillResult
    peak_demand_reduction_kw: float
    peak_demand_reduction_pct: float
    billed_peak_reduction_kw: float
    energy_cost_delta_eur: float
    capacity_charge_savings_eur: float
    feed_in_delta_eur: float
    energy_arbitrage_savings_eur: float
    tax_levy_savings_eur: float
    vat_savings_eur: float
    total_savings_eur: float
    total_savings_pct: float
    reconciled: bool
