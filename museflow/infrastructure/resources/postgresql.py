import asyncpg
from sqlalchemy import event
from sqlalchemy.engine import ExceptionContext
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine

from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

from museflow.infrastructure.settings.app import app_settings
from museflow.infrastructure.settings.database import database_settings


def create_engine(
    url: str,
    idle_in_transaction_timeout: int,
    pool_size: int,
    max_overflow: int,
    show_values_in_errors: bool,
) -> AsyncEngine:
    engine = create_async_engine(
        url=url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        # A pooled connection may have died since its last use (database restart, network cut, idle timeout): a cheap
        # ping on checkout replaces it, instead of failing the first query of a request.
        pool_pre_ping=True,
        # PostgreSQL terminates a session left idle in a transaction (value in ms): a remote call inside a unit of
        # work block fails loudly instead of holding locks and a connection.
        connect_args={
            "server_settings": {"idle_in_transaction_session_timeout": str(idle_in_transaction_timeout * 1000)},
        },
        hide_parameters=not show_values_in_errors,
    )

    if not show_values_in_errors:
        event.listen(engine.sync_engine, "handle_error", _drop_error_detail)

    return engine


def create_engine_from_settings() -> AsyncEngine:
    """Builds the engine of an entrypoint: call it when the entrypoint starts, in the event loop that will use it.

    A pooled engine is bound to the loop of its first connection and must not cross a `fork()`: each process (and each
    CLI run) creates its own, and disposes of it on shutdown.

    Raises:
        RuntimeError: If the database settings are missing.
    """
    if database_settings.URI is None:
        raise RuntimeError("Did you forget to export DATABASE_ env vars?")

    engine = create_engine(
        str(database_settings.URI.get_secret_value()),
        idle_in_transaction_timeout=database_settings.IDLE_IN_TRANSACTION_TIMEOUT,
        pool_size=database_settings.POOL_SIZE,
        max_overflow=database_settings.MAX_OVERFLOW,
        show_values_in_errors=database_settings.SHOW_VALUES_IN_ERRORS,
    )

    # The statements, without their parameters, and the connections of the pool. Instrumented once per process (a
    # second engine would not be): each entrypoint builds one.
    if app_settings.TELEMETRY_ENABLED:
        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine)  # type: ignore[no-untyped-call]

    return engine


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=engine,
        # An async session can't lazy load: an attribute the commit expired would fail when read after it
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )


def _drop_error_detail(context: ExceptionContext) -> None:
    """Drops the `DETAIL` PostgreSQL adds to an error, which quotes the refused values, up to a whole row.

    Accepted risk: asyncpg quotes the first 40 characters of a value it can't encode, in the message itself. Only a
    bug of ours passes one.
    """
    postgres_error = context.original_exception.__cause__
    if isinstance(postgres_error, asyncpg.PostgresError):
        postgres_error.detail = None
