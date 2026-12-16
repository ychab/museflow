import json
import logging
import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from museflow.infrastructure.observability.loggers.context import request_id_var
from museflow.infrastructure.observability.loggers.formatters import JsonFormatter


class TestJsonFormatter:
    @pytest.fixture
    def record(self) -> logging.LogRecord:
        logger = logging.getLogger("museflow.tests")
        return logger.makeRecord(
            name=logger.name,
            level=logging.INFO,
            fn="module.py",
            lno=42,
            msg="Tracks: %d found",
            args=(3,),
            exc_info=None,
            func="search",
        )

    def test__line__fields(self, record: logging.LogRecord) -> None:
        record.created = 1_700_000_000.123456

        line = json.loads(JsonFormatter().format(record))

        assert line == {
            "timestamp": "2023-11-14T22:13:20.123+00:00",
            "level": "INFO",
            "logger": "museflow.tests",
            "function": "search",
            "line": 42,
            "message": "Tracks: 3 found",
        }

    def test__trace__ids(self, record: logging.LogRecord) -> None:
        with TracerProvider().get_tracer("tests").start_as_current_span("task") as span:
            line = json.loads(JsonFormatter().format(record))

        span_context = span.get_span_context()
        assert line["trace_id"] == trace.format_trace_id(span_context.trace_id)
        assert line["span_id"] == trace.format_span_id(span_context.span_id)

    @pytest.fixture
    def request_id(self) -> Iterator[str]:
        token = request_id_var.set("web-1a2b")
        yield "web-1a2b"
        request_id_var.reset(token)

    def test__request_id(self, record: logging.LogRecord, request_id: str) -> None:
        line = json.loads(JsonFormatter().format(record))

        assert line["request_id"] == request_id

    def test__extra__nested__serialized(self, record: logging.LogRecord) -> None:
        user_id = uuid.uuid4()
        # As `extra=` does; a key named after a field of the line stays apart from it
        record.__dict__.update({"user_id": user_id, "cost": Decimal("0.0123"), "found": 3, "level_name": "kept"})

        line = json.loads(JsonFormatter().format(record))

        assert line["level"] == "INFO"
        assert line["extra"] == {"user_id": str(user_id), "cost": "0.0123", "found": 3, "level_name": "kept"}

    def test__uvicorn_color_message__left_out(self, record: logging.LogRecord) -> None:
        record.__dict__.update({"color_message": "\x1b[32mINFO\x1b[0m"})

        assert "extra" not in json.loads(JsonFormatter().format(record))

    def test__exception__traceback(self, record: logging.LogRecord) -> None:
        try:
            raise ValueError("Malformed reply")
        except ValueError as e:
            record.exc_info = (type(e), e, e.__traceback__)

        line = json.loads(JsonFormatter().format(record))

        assert line["exception"].startswith("Traceback (most recent call last):")
        assert line["exception"].endswith("ValueError: Malformed reply")
