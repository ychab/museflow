from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

from opentelemetry import context
from opentelemetry.propagate import extract
from opentelemetry.propagate import inject

# The W3C header a trace context travels in, between processes
_TRACEPARENT: Final[str] = "traceparent"


def get_trace_context() -> str | None:
    """The `traceparent` of the span under way, for another process to continue its trace; None outside a trace."""
    carrier: dict[str, str] = {}
    inject(carrier)
    return carrier.get(_TRACEPARENT)


@contextmanager
def attach_trace_context(trace_context: str | None) -> Iterator[None]:
    """Runs the block under the trace a `get_trace_context` caught in another process; under no trace without one."""
    if trace_context is None:
        yield
        return

    token = context.attach(extract({_TRACEPARENT: trace_context}))
    try:
        yield
    finally:
        context.detach(token)
