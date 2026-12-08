import logging
from typing import Final


class HealthCheckAccessFilter(logging.Filter):
    """Drops the access lines of the containers' health checks, which call the API from the loopback every few seconds.

    A client's calls of the health check stay logged: unauthenticated, each one opens a database session.
    """

    _HEALTH_CHECK_PATH: Final[str] = "/health"
    _LOOPBACK_PREFIX: Final[str] = "127.0.0.1:"

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn's access record: (client address, method, path with its query, HTTP version, status code)
        args = record.args
        if not isinstance(args, tuple) or len(args) < 3:
            return True
        return not (str(args[0]).startswith(self._LOOPBACK_PREFIX) and args[2] == self._HEALTH_CHECK_PATH)
