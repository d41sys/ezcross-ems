import asyncio
import os
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

import app.models  # noqa: F401 — import all models so autogenerate detects them
from alembic import context
from app.core.config import settings
from app.core.database import Base

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Override sqlalchemy.url from app settings
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

# Interpret the config file for Python logging.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here for 'autogenerate' support
target_metadata = Base.metadata


def _include_object(
    object_,  # type: ignore[no-untyped-def]
    name,  # type: ignore[no-untyped-def]
    type_,  # type: ignore[no-untyped-def]
    reflected,  # type: ignore[no-untyped-def]
    compare_to,  # type: ignore[no-untyped-def]
) -> bool:
    only_tables = os.getenv("ALEMBIC_ONLY_TABLES", "").strip()
    if not only_tables:
        return True

    allowed = {table.strip() for table in only_tables.split(",") if table.strip()}
    if not allowed:
        return True

    if type_ == "table":
        return name in allowed

    table = getattr(object_, "table", None)
    if table is not None and getattr(table, "name", None) is not None:
        return table.name in allowed

    if reflected and compare_to is not None:
        compare_table = getattr(compare_to, "table", None)
        if (
            compare_table is not None
            and getattr(compare_table, "name", None) is not None
        ):
            return compare_table.name in allowed

    return True


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=_include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):  # type: ignore[no-untyped-def]
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=_include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations in 'online' async mode."""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
