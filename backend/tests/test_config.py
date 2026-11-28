import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_rejects_unresolved_database_url_placeholder() -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL must be a concrete"):
        Settings(
            DATABASE_URL="${DATABASE_URL}",
            SECRET_KEY="x" * 32,
        )


def test_settings_rejects_sync_postgres_database_url() -> None:
    with pytest.raises(ValidationError, match="postgresql\\+asyncpg"):
        Settings(
            DATABASE_URL="postgresql://digires:digires_dev@localhost:5432/digires",
            SECRET_KEY="x" * 32,
        )
