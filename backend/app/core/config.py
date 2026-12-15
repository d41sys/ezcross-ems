"""Application configuration and startup validation."""

import json
import math
from pathlib import Path
from typing import Annotated, Self
from urllib.parse import ParseResult, urlparse

from ezcross_engine.forecasting.innova_m1_data import default_ioe_digires_dir
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.constants import (
    ALWAYS_REJECTED_SECRET_KEYS,
    DEFAULT_DB_MAX_OVERFLOW,
    DEFAULT_DB_POOL_RECYCLE_SECONDS,
    DEFAULT_DB_POOL_SIZE,
    DEFAULT_DB_POOL_TIMEOUT_SECONDS,
    DEFAULT_DEV_DATABASE_URL,
    DEFAULT_DEV_SECRET_KEY,
    DEFAULT_RATE_LIMIT_PER_MINUTE,
    KNOWN_WEAK_SECRET_KEYS,
    MAX_ACCESS_TOKEN_EXPIRE_HOURS,
    MAX_AGENT_RETRIES,
    MAX_DB_MAX_OVERFLOW,
    MAX_DB_POOL_RECYCLE_SECONDS,
    MAX_DB_POOL_SIZE,
    MAX_DB_POOL_TIMEOUT_SECONDS,
    MAX_HTTP_TIMEOUT_SECONDS,
    MAX_RATE_LIMIT_PER_MINUTE,
    MIN_ACCESS_TOKEN_EXPIRE_HOURS,
    MIN_PROD_SECRET_UNIQUE_CHARS,
    MIN_SECRET_KEY_LENGTH,
    NON_DEV_ENVIRONMENTS,
    VALID_AGENT_PROVIDERS,
    VALID_ENVIRONMENTS,
    VALID_LOG_LEVELS,
    WEAK_SECRET_SUBSTRINGS,
)


def _parse_strict_int(
    value: object, *, field_name: str, min_value: int, max_value: int
) -> int:
    """Validate an integer setting while rejecting booleans, floats, NaN/Inf, and out-of-range values."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer, not a boolean.")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{field_name} must be a finite integer.")
        raise ValueError(f"{field_name} must be an integer, not a float.")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError(f"{field_name} must be an integer.")
        try:
            parsed = int(stripped)
        except ValueError as exc:
            raise ValueError(f"{field_name} must be an integer.") from exc
    else:
        raise ValueError(f"{field_name} must be an integer.")
    if parsed < min_value or parsed > max_value:
        raise ValueError(
            f"{field_name} must be between {min_value} and {max_value}, got {parsed}."
        )
    return parsed


def _parse_strict_positive_float(
    value: object, *, field_name: str, max_value: float
) -> float:
    """Validate a finite positive float setting while rejecting booleans and NaN/Inf."""
    if isinstance(value, bool):
        raise ValueError(
            f"{field_name} must be a finite positive number, not a boolean."
        )
    if isinstance(value, (int, float)):
        parsed = float(value)
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError(f"{field_name} must be a finite positive number.")
        try:
            parsed = float(stripped)
        except ValueError as exc:
            raise ValueError(f"{field_name} must be a finite positive number.") from exc
    else:
        raise ValueError(f"{field_name} must be a finite positive number.")
    if not math.isfinite(parsed) or parsed <= 0.0 or parsed > max_value:
        raise ValueError(
            f"{field_name} must be a finite number in (0, {max_value}], got {parsed}."
        )
    return parsed


def _validate_url_port(parsed_url: ParseResult, *, field_name: str, raw: str) -> None:
    try:
        _ = parsed_url.port
    except ValueError as exc:
        raise ValueError(f"Invalid port in {field_name}: {raw!r}.") from exc


def _validate_http_url(value: str, *, field_name: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must be a non-empty HTTP(S) URL.")
    if "${" in stripped or "}" in stripped:
        raise ValueError(
            f"{field_name} must be a concrete URL, not an unresolved placeholder."
        )
    if any(ch.isspace() or ord(ch) < 32 for ch in stripped):
        raise ValueError(
            f"{field_name} must not contain whitespace or control characters."
        )
    parsed = urlparse(stripped)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(
            f"{field_name} must be a valid http:// or https:// URL with a host."
        )
    _validate_url_port(parsed, field_name=field_name, raw=stripped)
    return stripped


def _normalize_cors_origin(raw_origin: str) -> str | None:
    origin = raw_origin.strip()
    if not origin:
        return None
    if any(ch.isspace() or ord(ch) < 32 for ch in origin):
        raise ValueError(
            f"Invalid CORS origin {raw_origin!r}: must not contain whitespace or control characters."
        )
    if origin == "*":
        return "*"
    normalized = origin.rstrip("/")
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(
            f"Invalid CORS origin {raw_origin!r}: must use http:// or https:// with a host."
        )
    _validate_url_port(parsed, field_name="CORS_ORIGINS", raw=raw_origin)
    if parsed.path not in {"", "/"} or parsed.params or parsed.query or parsed.fragment:
        raise ValueError(
            f"Invalid CORS origin {raw_origin!r}: origin must not include a path, query, or fragment."
        )
    return normalized


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ENVIRONMENT: str = "development"
    DATABASE_URL: str = DEFAULT_DEV_DATABASE_URL
    SECRET_KEY: str = DEFAULT_DEV_SECRET_KEY
    ACCESS_TOKEN_EXPIRE_HOURS: int = 24
    REDIS_URL: str = "redis://localhost:6379/0"
    DEBUG: bool = False
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )
    CORS_ALLOW_CREDENTIALS: bool = True
    LOG_LEVEL: str = "info"

    # Database connection pool settings
    DB_POOL_SIZE: int = DEFAULT_DB_POOL_SIZE
    DB_MAX_OVERFLOW: int = DEFAULT_DB_MAX_OVERFLOW
    DB_POOL_TIMEOUT_SECONDS: float = DEFAULT_DB_POOL_TIMEOUT_SECONDS
    DB_POOL_RECYCLE_SECONDS: int = DEFAULT_DB_POOL_RECYCLE_SECONDS

    # API rate limiting
    RATE_LIMIT_PER_MINUTE: int = DEFAULT_RATE_LIMIT_PER_MINUTE

    # IoE platform integration (Phase F.1/F.2)
    # Set to the NGSI-LD base URL of the IoE platform, e.g.:
    # IOE_BASE_URL=https://ioe.digires.eu
    # Leave unset to run in mock/offline mode.
    IOE_BASE_URL: str | None = None

    # NGSI-LD Context Broker (ETSI GS CIM 009 v1.8)
    NGSI_LD_BROKER_URL: str | None = None
    NGSI_LD_TENANT: str | None = None
    NGSI_LD_TIMEOUT_SECONDS: float = 20.0
    NGSI_LD_AUTH_TOKEN: str | None = None

    # Agent model gateway
    AGENT_PROVIDER: str = "disabled"  # disabled | fake | openai
    AGENT_MODEL: str | None = None
    OPENAI_API_KEY: str | None = None
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    AGENT_TIMEOUT_SECONDS: float = 60.0
    AGENT_MAX_RETRIES: int = 2
    # Shared secret between FastAPI and ezc-server for WS ticket redeem.
    # Empty rejects every redeem call until set.
    EZC_SERVER_SECRET: str = ""
    # Open-Meteo weather covariate crawler (free, no API key).
    OPEN_METEO_FORECAST_URL: str = "https://api.open-meteo.com/v1/forecast"
    OPEN_METEO_ARCHIVE_URL: str = "https://archive-api.open-meteo.com/v1/archive"
    OPEN_METEO_TIMEOUT_SECONDS: float = 20.0

    # Day-ahead electricity price feed (Energy-Charts / Fraunhofer ISE, CC-BY, no API key).
    DAY_AHEAD_PRICE_API_URL: str = "https://api.energy-charts.info/price"
    DAY_AHEAD_PRICE_TIMEOUT_SECONDS: float = 20.0

    # ioe-digires checkout the Innova M1 model reads in place (checkpoints, data, Korea reference; read-only).
    # Default: ../ioe-digires next to this repo.
    IOE_DIGIRES_DIR: Path = Field(default_factory=default_ioe_digires_dir)

    # Gurobi license for the MetaLearn bilevel aggregator engine. Either
    # set GRB_LICENSE_FILE (path to a gurobi.lic file), or the three WLS
    # (Web License Service) credentials. Unset → gurobipy's bundled free
    # "size-limited" mode only (roughly 1 building x 24 steps).
    GRB_LICENSE_FILE: str | None = None
    GRB_WLSACCESSID: str | None = None
    GRB_WLSSECRET: str | None = None
    GRB_LICENSEID: str | None = None

    @property
    def is_production(self) -> bool:
        """True when running in production."""
        return self.ENVIRONMENT == "production"

    @property
    def is_non_dev(self) -> bool:
        """True when running in staging or production."""
        return self.ENVIRONMENT in NON_DEV_ENVIRONMENTS

    @field_validator("ENVIRONMENT", mode="before")
    @classmethod
    def validate_environment(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("ENVIRONMENT must be a string.")
        normalized = v.strip().lower()
        if normalized not in VALID_ENVIRONMENTS:
            allowed = ", ".join(sorted(VALID_ENVIRONMENTS))
            raise ValueError(f"ENVIRONMENT must be one of: {allowed}.")
        return normalized

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def validate_log_level(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("LOG_LEVEL must be a string.")
        normalized = v.strip().lower()
        if normalized not in VALID_LOG_LEVELS:
            allowed = ", ".join(sorted(VALID_LOG_LEVELS))
            raise ValueError(f"LOG_LEVEL must be one of: {allowed}.")
        return normalized

    @field_validator("AGENT_PROVIDER", mode="before")
    @classmethod
    def validate_agent_provider(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("AGENT_PROVIDER must be a string.")
        normalized = v.strip().lower()
        if normalized not in VALID_AGENT_PROVIDERS:
            allowed = ", ".join(sorted(VALID_AGENT_PROVIDERS))
            raise ValueError(f"AGENT_PROVIDER must be one of: {allowed}.")
        return normalized

    @field_validator("SECRET_KEY", mode="before")
    @classmethod
    def secret_key_must_be_strong(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("SECRET_KEY must be a string.")
        stripped = v.strip()
        if stripped != v:
            raise ValueError("SECRET_KEY must not have leading or trailing whitespace.")
        if (
            stripped.lower() in ALWAYS_REJECTED_SECRET_KEYS
            or len(stripped) < MIN_SECRET_KEY_LENGTH
        ):
            raise ValueError(
                "SECRET_KEY must be at least 32 characters and not a known default. "
                "Generate one with: python -c "
                '"import secrets; print(secrets.token_hex(32))"'
            )
        return stripped

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def database_url_must_be_async_postgres(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("DATABASE_URL must be a string.")
        stripped = v.strip()
        if "${" in stripped or "}" in stripped:
            raise ValueError(
                "DATABASE_URL must be a concrete SQLAlchemy URL, not an unresolved "
                "environment placeholder."
            )
        if not stripped.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "DATABASE_URL must use the async PostgreSQL driver, for example "
                "postgresql+asyncpg://user:password@localhost:5432/database."
            )
        parsed = urlparse(stripped.replace("+asyncpg", "", 1))
        if not parsed.hostname or not parsed.path.lstrip("/"):
            raise ValueError(
                "DATABASE_URL must include a hostname and database name, for example "
                "postgresql+asyncpg://user:password@localhost:5432/database."
            )
        _validate_url_port(parsed, field_name="DATABASE_URL", raw=stripped)
        return stripped

    @field_validator("REDIS_URL", mode="before")
    @classmethod
    def validate_redis_url(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("REDIS_URL must be a string.")
        stripped = v.strip()
        if not stripped or "${" in stripped or "}" in stripped:
            raise ValueError(
                "REDIS_URL must be a concrete Redis URL, not empty or an unresolved placeholder."
            )
        parsed = urlparse(stripped)
        if parsed.scheme in {"redis", "rediss"}:
            if not parsed.hostname:
                raise ValueError("REDIS_URL must include a hostname.")
            _validate_url_port(parsed, field_name="REDIS_URL", raw=stripped)
        elif parsed.scheme == "unix":
            if not parsed.path:
                raise ValueError(
                    "REDIS_URL with unix:// scheme must include a socket path."
                )
        else:
            raise ValueError(
                "REDIS_URL must use redis://, rediss://, or unix:// scheme."
            )
        return stripped

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: object) -> list[str]:
        raw_items: list[str]
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                try:
                    decoded = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        "CORS_ORIGINS JSON value could not be parsed."
                    ) from exc
                if not isinstance(decoded, list) or not all(
                    isinstance(item, str) for item in decoded
                ):
                    raise ValueError("CORS_ORIGINS JSON must be an array of strings.")
                raw_items = decoded
            else:
                raw_items = stripped.split(",")
        elif isinstance(v, (list, tuple)):
            if not all(isinstance(item, str) for item in v):
                raise ValueError("CORS_ORIGINS entries must all be strings.")
            raw_items = list(v)
        else:
            raise ValueError(
                "CORS_ORIGINS must be a list of origin strings or a comma-separated string."
            )

        cleaned: list[str] = []
        seen: set[str] = set()
        for item in raw_items:
            normalized = _normalize_cors_origin(item)
            if normalized is None or normalized in seen:
                continue
            seen.add(normalized)
            cleaned.append(normalized)
        return cleaned

    @field_validator("IOE_BASE_URL", mode="before")
    @classmethod
    def validate_ioe_base_url(cls, v: object) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("IOE_BASE_URL must be a string or None.")
        if not v.strip():
            return None
        return _validate_http_url(v, field_name="IOE_BASE_URL")

    @field_validator("NGSI_LD_BROKER_URL", mode="before")
    @classmethod
    def validate_ngsi_ld_broker_url(cls, v: object) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("NGSI_LD_BROKER_URL must be a string or None.")
        if not v.strip():
            return None
        return _validate_http_url(v, field_name="NGSI_LD_BROKER_URL")

    @field_validator("NGSI_LD_TENANT", "NGSI_LD_AUTH_TOKEN", mode="before")
    @classmethod
    def validate_optional_ngsi_ld_str(cls, v: object) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("NGSI-LD setting must be a string or None.")
        stripped = v.strip()
        if not stripped:
            return None
        if any(ord(ch) < 32 or ch in "\r\n" for ch in stripped):
            raise ValueError("NGSI-LD setting must not contain control characters.")
        return stripped

    @field_validator("NGSI_LD_TIMEOUT_SECONDS", mode="before")
    @classmethod
    def validate_ngsi_ld_timeout_seconds(cls, v: object) -> float:
        return _parse_strict_positive_float(
            v,
            field_name="NGSI_LD_TIMEOUT_SECONDS",
            max_value=MAX_HTTP_TIMEOUT_SECONDS,
        )

    @field_validator("OPENAI_BASE_URL", mode="before")
    @classmethod
    def validate_openai_base_url(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("OPENAI_BASE_URL must be a string.")
        return _validate_http_url(v, field_name="OPENAI_BASE_URL")

    @field_validator("OPEN_METEO_FORECAST_URL", mode="before")
    @classmethod
    def validate_open_meteo_forecast_url(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("OPEN_METEO_FORECAST_URL must be a string.")
        return _validate_http_url(v, field_name="OPEN_METEO_FORECAST_URL")

    @field_validator("OPEN_METEO_ARCHIVE_URL", mode="before")
    @classmethod
    def validate_open_meteo_archive_url(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("OPEN_METEO_ARCHIVE_URL must be a string.")
        return _validate_http_url(v, field_name="OPEN_METEO_ARCHIVE_URL")

    @field_validator("DAY_AHEAD_PRICE_API_URL", mode="before")
    @classmethod
    def validate_day_ahead_price_api_url(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("DAY_AHEAD_PRICE_API_URL must be a string.")
        return _validate_http_url(v, field_name="DAY_AHEAD_PRICE_API_URL")

    @field_validator("ACCESS_TOKEN_EXPIRE_HOURS", mode="before")
    @classmethod
    def validate_access_token_expire_hours(cls, v: object) -> int:
        return _parse_strict_int(
            v,
            field_name="ACCESS_TOKEN_EXPIRE_HOURS",
            min_value=MIN_ACCESS_TOKEN_EXPIRE_HOURS,
            max_value=MAX_ACCESS_TOKEN_EXPIRE_HOURS,
        )

    @field_validator("DB_POOL_SIZE", mode="before")
    @classmethod
    def validate_db_pool_size(cls, v: object) -> int:
        return _parse_strict_int(
            v,
            field_name="DB_POOL_SIZE",
            min_value=1,
            max_value=MAX_DB_POOL_SIZE,
        )

    @field_validator("DB_MAX_OVERFLOW", mode="before")
    @classmethod
    def validate_db_max_overflow(cls, v: object) -> int:
        return _parse_strict_int(
            v,
            field_name="DB_MAX_OVERFLOW",
            min_value=0,
            max_value=MAX_DB_MAX_OVERFLOW,
        )

    @field_validator("DB_POOL_TIMEOUT_SECONDS", mode="before")
    @classmethod
    def validate_db_pool_timeout_seconds(cls, v: object) -> float:
        return _parse_strict_positive_float(
            v,
            field_name="DB_POOL_TIMEOUT_SECONDS",
            max_value=MAX_DB_POOL_TIMEOUT_SECONDS,
        )

    @field_validator("DB_POOL_RECYCLE_SECONDS", mode="before")
    @classmethod
    def validate_db_pool_recycle_seconds(cls, v: object) -> int:
        return _parse_strict_int(
            v,
            field_name="DB_POOL_RECYCLE_SECONDS",
            min_value=1,
            max_value=MAX_DB_POOL_RECYCLE_SECONDS,
        )

    @field_validator("RATE_LIMIT_PER_MINUTE", mode="before")
    @classmethod
    def validate_rate_limit_per_minute(cls, v: object) -> int:
        return _parse_strict_int(
            v,
            field_name="RATE_LIMIT_PER_MINUTE",
            min_value=1,
            max_value=MAX_RATE_LIMIT_PER_MINUTE,
        )

    @field_validator("AGENT_TIMEOUT_SECONDS", mode="before")
    @classmethod
    def validate_agent_timeout_seconds(cls, v: object) -> float:
        return _parse_strict_positive_float(
            v,
            field_name="AGENT_TIMEOUT_SECONDS",
            max_value=MAX_HTTP_TIMEOUT_SECONDS,
        )

    @field_validator("OPEN_METEO_TIMEOUT_SECONDS", mode="before")
    @classmethod
    def validate_open_meteo_timeout_seconds(cls, v: object) -> float:
        return _parse_strict_positive_float(
            v,
            field_name="OPEN_METEO_TIMEOUT_SECONDS",
            max_value=MAX_HTTP_TIMEOUT_SECONDS,
        )

    @field_validator("DAY_AHEAD_PRICE_TIMEOUT_SECONDS", mode="before")
    @classmethod
    def validate_day_ahead_price_timeout_seconds(cls, v: object) -> float:
        return _parse_strict_positive_float(
            v,
            field_name="DAY_AHEAD_PRICE_TIMEOUT_SECONDS",
            max_value=MAX_HTTP_TIMEOUT_SECONDS,
        )

    @field_validator("AGENT_MAX_RETRIES", mode="before")
    @classmethod
    def validate_agent_max_retries(cls, v: object) -> int:
        return _parse_strict_int(
            v,
            field_name="AGENT_MAX_RETRIES",
            min_value=0,
            max_value=MAX_AGENT_RETRIES,
        )

    @model_validator(mode="after")
    def enforce_non_dev_security_invariants(self) -> Self:
        if not self.is_non_dev:
            return self

        lowered_secret = self.SECRET_KEY.lower()
        if lowered_secret in KNOWN_WEAK_SECRET_KEYS or any(
            marker in lowered_secret for marker in WEAK_SECRET_SUBSTRINGS
        ):
            raise ValueError(
                "SECRET_KEY must be replaced with a strong secret in staging/production."
            )
        if len(set(self.SECRET_KEY)) < MIN_PROD_SECRET_UNIQUE_CHARS:
            raise ValueError(
                "SECRET_KEY has insufficient character diversity for staging/production."
            )

        if (
            self.DATABASE_URL == DEFAULT_DEV_DATABASE_URL
            or "CHANGE_ME" in self.DATABASE_URL
        ):
            raise ValueError(
                "DATABASE_URL must be explicitly configured with non-default credentials in staging/production."
            )

        if self.CORS_ALLOW_CREDENTIALS and "*" in self.CORS_ORIGINS:
            raise ValueError(
                "Wildcard CORS origin '*' cannot be used with credentials in staging/production."
            )

        if self.is_production and self.DEBUG:
            raise ValueError("DEBUG must be False when ENVIRONMENT is 'production'.")

        return self


settings: Settings = Settings()
