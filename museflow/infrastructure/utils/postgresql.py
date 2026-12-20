import asyncpg
from sqlalchemy import event
from sqlalchemy.engine import ExceptionContext
from sqlalchemy.ext.asyncio import AsyncEngine


def hide_values_in_errors(engine: AsyncEngine) -> None:
    """Keeps the values of a failed statement out of its error, so out of the logs and the traces.

    Accepted risk: asyncpg quotes the first 40 characters of a value it can't encode, in the message itself. Only a
    bug of ours passes one.
    """
    engine.sync_engine.hide_parameters = True
    event.listen(engine.sync_engine, "handle_error", _drop_error_detail)


def _drop_error_detail(context: ExceptionContext) -> None:
    """Drops the `DETAIL` PostgreSQL adds to an error, which quotes the refused values, up to a whole row."""
    postgres_error = context.original_exception.__cause__
    if isinstance(postgres_error, asyncpg.PostgresError):
        postgres_error.detail = None
