"""Celery task: generate hourly demand profiles asynchronously."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from decimal import Decimal
from numbers import Real
from typing import Any, Concatenate, Protocol, cast

from app.models.enums import Country
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

_SUPPORTED_COUNTRIES: frozenset[str] = frozenset(country.value for country in Country)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)\S+"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^:\s/]*:)[^@\s/]+@"),
        r"\1[REDACTED]@",
    ),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|token|secret|password|passwd|pwd)\s*[=:]\s*\S+"
        ),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
)


class _AsyncResult(Protocol):
    id: str | None


class _BoundTask(Protocol):
    def update_state(
        self,
        *,
        state: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None: ...


class _CeleryTask[**P, R](Protocol):
    name: str

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R: ...

    def delay(self, *args: P.args, **kwargs: P.kwargs) -> _AsyncResult: ...

    def apply_async(
        self,
        args: tuple[Any, ...] | None = None,
        kwargs: dict[str, Any] | None = None,
        **options: Any,
    ) -> _AsyncResult: ...


def _celery_bound_task[**P, R](
    *,
    name: str,
) -> Callable[[Callable[Concatenate[_BoundTask, P], R]], _CeleryTask[P, R]]:
    def _decorator(
        func: Callable[Concatenate[_BoundTask, P], R],
    ) -> _CeleryTask[P, R]:
        return cast(_CeleryTask[P, R], celery_app.task(bind=True, name=name)(func))

    return _decorator


def _sanitize_error(exc: BaseException, *, max_len: int = 200) -> str:
    """Return a single-line, credential-redacted error summary."""
    raw = str(exc).replace("\r", " ").replace("\n", " ").strip()
    if not raw:
        raw = type(exc).__name__
    for pattern, replacement in _SECRET_PATTERNS:
        raw = pattern.sub(replacement, raw)
    return raw[:max_len]


def _safe_update_state(
    task: _BoundTask,
    *,
    state: str,
    meta: dict[str, Any],
) -> None:
    try:
        task.update_state(state=state, meta=meta)
    except Exception as exc:
        logger.debug(
            "Demand task state update skipped (state=%s): %s",
            state,
            _sanitize_error(exc),
        )


def _validate_inputs(environment_id: object, country: object) -> tuple[int, str]:
    if (
        not isinstance(environment_id, int)
        or isinstance(environment_id, bool)
        or environment_id <= 0
    ):
        raise ValueError("Invalid environment_id: expected a positive integer")
    if not isinstance(country, str) or not country.strip():
        raise ValueError("Invalid country: expected a non-empty country code")
    normalized_country = country.strip().upper()
    if normalized_country not in _SUPPORTED_COUNTRIES:
        raise ValueError(
            f"Unsupported country '{normalized_country}'. "
            f"Supported: {sorted(_SUPPORTED_COUNTRIES)}"
        )
    return environment_id, normalized_country


def _validate_series(
    values: object,
    *,
    name: str,
    non_negative: bool = False,
) -> list[float]:
    if not isinstance(values, list) or not values:
        raise ValueError(f"Generated {name} profile is empty or malformed")

    validated: list[float] = []
    for idx, item in enumerate(values):
        if isinstance(item, bool) or not isinstance(item, (int, float, Decimal, Real)):
            raise ValueError(
                f"Generated {name} profile contains non-numeric value at index {idx}"
            )
        numeric = float(item)
        if not math.isfinite(numeric):
            raise ValueError(
                f"Generated {name} profile contains non-finite value at index {idx}"
            )
        if non_negative and numeric < 0.0:
            raise ValueError(
                f"Generated {name} profile contains negative value at index {idx}"
            )
        validated.append(numeric)

    return validated


@_celery_bound_task(name="demand.generate_profiles")
def generate_demand_profiles_task(
    self: _BoundTask,
    environment_id: int,
    country: str,
) -> dict[str, Any]:
    """Generate 8,760h demand profiles for an environment asynchronously."""
    try:
        validated_env_id, normalized_country = _validate_inputs(environment_id, country)

        _safe_update_state(
            self,
            state="PROGRESS",
            meta={"percent": 0, "status": "Starting..."},
        )

        from app.services.calculations.demand_electricity import (
            generate_electricity_profile,
        )
        from app.services.calculations.demand_heating import generate_heating_profile
        from app.services.calculations.outdoor_temperature import (
            generate_temperature_profile,
        )

        raw_temps = generate_temperature_profile(normalized_country)
        temps = _validate_series(raw_temps, name="temperature", non_negative=False)
        _safe_update_state(
            self,
            state="PROGRESS",
            meta={"percent": 20, "status": "Temperature profile done"},
        )

        # Heating profile (residential default for now)
        raw_heating = generate_heating_profile(temps, "RESIDENTIAL", 1000.0)
        heating = _validate_series(raw_heating, name="heating", non_negative=True)
        _safe_update_state(
            self,
            state="PROGRESS",
            meta={"percent": 60, "status": "Demand profiles done"},
        )

        raw_electricity = generate_electricity_profile("RESIDENTIAL", 1000.0)
        electricity = _validate_series(
            raw_electricity, name="electricity", non_negative=True
        )
        _safe_update_state(
            self,
            state="PROGRESS",
            meta={"percent": 90, "status": "Electricity done"},
        )

        heating_peak = max(heating)
        heating_annual = math.fsum(heating)
        electricity_peak = max(electricity)
        electricity_annual = math.fsum(electricity)

        if not all(
            math.isfinite(val)
            for val in (
                heating_peak,
                heating_annual,
                electricity_peak,
                electricity_annual,
            )
        ):
            raise ValueError("Computed demand summary metrics contain non-finite value")

        return {
            "environment_id": validated_env_id,
            "profiles_count": 2,
            "status": "complete",
            "profiles": {
                "heating": {
                    "demand_type": "SPACE_HEATING",
                    "resolution": "hourly",
                    "values": heating,
                    "peak_kw": heating_peak,
                    "annual_kwh": heating_annual,
                },
                "electricity": {
                    "demand_type": "ELECTRICITY",
                    "resolution": "hourly",
                    "values": electricity,
                    "peak_kw": electricity_peak,
                    "annual_kwh": electricity_annual,
                },
            },
        }
    except Exception as exc:
        sanitized = _sanitize_error(exc, max_len=200)
        logger.error(
            "Demand profile generation failed: environment_id=%r country=%r error=%s",
            environment_id,
            country,
            sanitized,
        )
        _safe_update_state(
            self,
            state="FAILURE",
            meta={"environment_id": environment_id, "error": sanitized},
        )
        return {
            "environment_id": environment_id,
            "profiles_count": 0,
            "status": "failed",
            "error": sanitized,
        }
