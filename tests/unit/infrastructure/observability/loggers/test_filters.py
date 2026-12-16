import logging

import pytest

from museflow.infrastructure.observability.loggers.filters import HealthCheckAccessFilter


class TestHealthCheckAccessFilter:
    @pytest.mark.parametrize(
        ("msg", "args", "expected"),
        [
            pytest.param(
                '%s - "%s %s HTTP/%s" %d', ("127.0.0.1:0", "GET", "/health", "1.1", 200), False, id="health__loopback"
            ),
            pytest.param(
                '%s - "%s %s HTTP/%s" %d',
                ("203.0.113.7:0", "GET", "/health", "1.1", 200),
                True,
                id="health__client",
            ),
            pytest.param(
                '%s - "%s %s HTTP/%s" %d',
                ("127.0.0.1:0", "GET", "/api/v1/tracks", "1.1", 200),
                True,
                id="other_path",
            ),
            pytest.param("Plain line", None, True, id="no_args"),
        ],
    )
    def test__filter(self, msg: str, args: tuple[object, ...] | None, expected: bool) -> None:
        record = logging.LogRecord(
            name="uvicorn.access",
            level=logging.INFO,
            pathname="h11_impl.py",
            lineno=1,
            msg=msg,
            args=args,
            exc_info=None,
        )

        assert HealthCheckAccessFilter().filter(record) is expected
