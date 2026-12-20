import asyncio
from logging.config import fileConfig

from alembic import context
from museflow.infrastructure.settings.database import database_settings
from museflow.infrastructure.utils.postgresql import hide_values_in_errors
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# ----------CUSTOM-----------------

# Programmatic callers (e.g. the migration test) may target another database.
if not config.get_main_option("sqlalchemy.url"):
    # The config is a ConfigParser, which reads a `%` as an interpolation: an encoded password (`%40`) doubles it
    database_uri = str(database_settings.URI.get_secret_value())  # type: ignore[union-attr]
    config.set_main_option("sqlalchemy.url", database_uri.replace("%", "%%"))

from museflow.infrastructure.adapters.database.models import Base

target_metadata = Base.metadata

# ----------END CUSTOM -----------------

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    # A constraint the existing rows break: its error would quote them
    if not database_settings.SHOW_VALUES_IN_ERRORS:
        hide_values_in_errors(connectable)

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
