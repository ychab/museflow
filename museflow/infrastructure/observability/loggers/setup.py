import logging.config
from copy import deepcopy
from typing import Any
from typing import Final

from rich.console import Console

from museflow.infrastructure.observability.loggers.filters import HealthCheckAccessFilter
from museflow.infrastructure.observability.loggers.formatters import JsonFormatter
from museflow.infrastructure.types import LogHandler
from museflow.infrastructure.types import LogLevel

LOGGER_MUSEFLOW: Final[str] = "museflow"

# Logs go to stderr, so that stdout only carries a command's results. The progress display shares this console: a log
# line then prints above it.
console_stderr: Final[Console] = Console(stderr=True)


default_conf: Final[dict[str, Any]] = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "default": {
            "format": "[%(asctime)s] %(levelname)s [%(name)s.%(funcName)s:%(lineno)d] %(message)s",
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
        "json": {
            "()": JsonFormatter,
        },
        "rich": {
            # RichHandler ignores the 'format' string usually, but 'datefmt' works
            "format": "%(message)s",
            "datefmt": "[%X]",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "level": "DEBUG",
            "formatter": "default",
            "stream": "ext://sys.stderr",
        },
        "rich": {
            "class": "rich.logging.RichHandler",
            "formatter": "rich",
            "level": "NOTSET",
            "console": f"ext://{__name__}.console_stderr",
            # Optional Rich settings
            "markup": False,
            "rich_tracebacks": True,
            "show_level": True,
            "show_path": False,
            "show_time": True,
        },
        "json": {
            "class": "logging.StreamHandler",
            "level": "DEBUG",
            "formatter": "json",
            "stream": "ext://sys.stderr",
        },
        "null": {
            "class": "logging.NullHandler",
        },
    },
    "loggers": {
        LOGGER_MUSEFLOW: {
            "level": "INFO",
            "handlers": ["console"],
            "propagate": False,
        },
        # Keeps its startup and shutdown messages, whatever the third-party level.
        "uvicorn": {
            "level": "INFO",
            "handlers": ["console"],
            "propagate": False,
        },
        # Keeps the worker's startup and its line per task received and done, whatever the third-party level.
        "celery": {
            "level": "INFO",
            "handlers": ["console"],
            "propagate": False,
        },
        # Follows the third-party level: a proxy usually keeps that trace in production.
        "uvicorn.access": {
            "level": "WARNING",
            "handlers": ["console"],
            "propagate": False,
        },
        # Stays at WARNING: from INFO, it logs the SQL with its parameters (tokens, password hashes).
        "sqlalchemy.engine": {
            "level": "WARNING",
            "handlers": ["console"],
            "propagate": False,
        },
        # Stays at WARNING: from INFO, it logs one line per request with its full URL, query string included.
        "httpx": {
            "level": "WARNING",
            "handlers": ["console"],
            "propagate": False,
        },
    },
    "root": {
        "level": "WARNING",
        "handlers": ["console"],
    },
}


def configure_loggers(
    level: LogLevel,
    third_party_level: LogLevel,
    handlers: list[LogHandler],
    propagate: bool = False,
) -> None:
    """Sends every logger to the same handlers, the application's at `level`.

    Args:
        third_party_level: The level of the libraries without one of their own, and of the uvicorn access logs.
        propagate: Whether the application's records also reach the root logger, where the tests capture them.
    """
    conf = deepcopy(default_conf)

    conf["loggers"][LOGGER_MUSEFLOW]["level"] = level
    conf["loggers"][LOGGER_MUSEFLOW]["propagate"] = propagate

    for logger in conf["loggers"].keys():
        conf["loggers"][logger]["handlers"] = handlers

    conf["root"]["handlers"] = handlers
    conf["root"]["level"] = third_party_level
    conf["loggers"]["uvicorn.access"]["level"] = third_party_level

    logging.config.dictConfig(conf)

    # dictConfig adds a logger's filters at each call, never removing the former ones: added once, here
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(log_filter, HealthCheckAccessFilter) for log_filter in access_logger.filters):
        access_logger.addFilter(HealthCheckAccessFilter())

    # stderr then carries JSON lines only: the progress display sharing the console stays silent
    console_stderr.quiet = "json" in handlers
