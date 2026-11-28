from pathlib import Path

from ezcross_engine.forecasting.innova_m1_data import default_ioe_digires_dir
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str
    SECRET_KEY: str
    ACCESS_TOKEN_EXPIRE_HOURS: int = 24
    REDIS_URL: str = "redis://localhost:6379/0"
    DEBUG: bool = False
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]
    LOG_LEVEL: str = "info"
    # IoE platform integration (Phase F.1/F.2)
    # Set to the NGSI-LD base URL of the IoE platform, e.g.:
    # IOE_BASE_URL=https://ioe.digires.eu
    # Leave unset to run in mock/offline mode.
    IOE_BASE_URL: str | None = None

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

    @field_validator("SECRET_KEY")
    @classmethod
    def secret_key_must_be_strong(cls, v: str) -> str:
        _KNOWN_DEFAULTS = {"", "changeme", "placeholder"}
        if v in _KNOWN_DEFAULTS or len(v) < 32:
            raise ValueError(
                "SECRET_KEY must be at least 32 characters and not a known default. "
                "Generate one with: python -c "
                '"import secrets; print(secrets.token_hex(32))"'
            )
        return v

    @field_validator("DATABASE_URL")
    @classmethod
    def database_url_must_be_async_postgres(cls, v: str) -> str:
        if "${" in v or "}" in v:
            raise ValueError(
                "DATABASE_URL must be a concrete SQLAlchemy URL, not an unresolved "
                "environment placeholder."
            )
        if not v.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "DATABASE_URL must use the async PostgreSQL driver, for example "
                "postgresql+asyncpg://user:password@localhost:5432/database."
            )
        return v


settings = Settings()  # type: ignore[call-arg]
