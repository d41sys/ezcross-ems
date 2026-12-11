"""Shared constants across the DigiRES backend."""

from typing import Final

HOURS_PER_YEAR: Final[int] = 8760

# Security & authentication defaults/bounds
MIN_SECRET_KEY_LENGTH: Final[int] = 32
MIN_PROD_SECRET_UNIQUE_CHARS: Final[int] = 8
DEFAULT_DEV_DATABASE_URL: Final[str] = (
    "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires"
)
DEFAULT_DEV_SECRET_KEY: Final[str] = "dev-only-insecure-secret-key-change-me-32b"
ALWAYS_REJECTED_SECRET_KEYS: Final[frozenset[str]] = frozenset(
    {"", "changeme", "placeholder"}
)
KNOWN_WEAK_SECRET_KEYS: Final[frozenset[str]] = frozenset(
    {
        "",
        "changeme",
        "placeholder",
        "secret",
        "dev-secret",
        "test-secret-key-do-not-use-in-production",
        "change_me_generate_with_secrets_token_hex_32",
        "generate-with-python-c-import-secrets-secrets.token_hex-32",
        DEFAULT_DEV_SECRET_KEY,
    }
)
WEAK_SECRET_SUBSTRINGS: Final[tuple[str, ...]] = (
    "changeme",
    "change_me",
    "placeholder",
    "do-not-use-in-production",
    "dev-only",
)

# Runtime environment, logging & agent provider values
VALID_ENVIRONMENTS: Final[frozenset[str]] = frozenset(
    {"development", "test", "staging", "production"}
)
NON_DEV_ENVIRONMENTS: Final[frozenset[str]] = frozenset({"staging", "production"})
VALID_LOG_LEVELS: Final[frozenset[str]] = frozenset(
    {"debug", "info", "warning", "error", "critical"}
)
VALID_AGENT_PROVIDERS: Final[frozenset[str]] = frozenset({"disabled", "fake", "openai"})

# Token TTL & rate-limit bounds
MIN_ACCESS_TOKEN_EXPIRE_HOURS: Final[int] = 1
MAX_ACCESS_TOKEN_EXPIRE_HOURS: Final[int] = 24 * 30
DEFAULT_RATE_LIMIT_PER_MINUTE: Final[int] = 200
MAX_RATE_LIMIT_PER_MINUTE: Final[int] = 100_000

# Database pool defaults & bounds
DEFAULT_DB_POOL_SIZE: Final[int] = 5
MAX_DB_POOL_SIZE: Final[int] = 100
DEFAULT_DB_MAX_OVERFLOW: Final[int] = 10
MAX_DB_MAX_OVERFLOW: Final[int] = 200
DEFAULT_DB_POOL_TIMEOUT_SECONDS: Final[float] = 30.0
MAX_DB_POOL_TIMEOUT_SECONDS: Final[float] = 300.0
DEFAULT_DB_POOL_RECYCLE_SECONDS: Final[int] = 1800
MAX_DB_POOL_RECYCLE_SECONDS: Final[int] = 86_400

# Outbound HTTP & retry bounds
MAX_HTTP_TIMEOUT_SECONDS: Final[float] = 600.0
MAX_AGENT_RETRIES: Final[int] = 10

# HTTP headers
WORKSPACE_ID_HEADER: Final[str] = "X-Workspace-ID"
