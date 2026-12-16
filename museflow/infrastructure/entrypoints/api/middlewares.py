import re
import uuid
from typing import Final

from starlette.datastructures import Headers
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from opentelemetry import trace

from museflow.infrastructure.entrypoints.api.const import REQUEST_ID_HEADER
from museflow.infrastructure.observability.loggers.context import request_id_var


class RequestIdMiddleware:
    """Names each request with an ID its answer carries, for a user to report and the owner to find its logs and trace.

    The client's own ID when it sends a well-formed one, the trace's otherwise, a random one when tracing is off.
    """

    # Keeps a client's ID safe to write in a log line, and short
    _CLIENT_REQUEST_ID: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9._-]{1,128}")
    _SPAN_ATTRIBUTE: Final[str] = "request.id"

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = self._get_request_id(Headers(scope=scope))

        # Never reset: each request runs in a task of its own, whose context ends with it, and the handler of an
        # unexpected error, which answers and logs after this middleware has given up, still reads it.
        request_id_var.set(request_id)
        trace.get_current_span().set_attribute(self._SPAN_ATTRIBUTE, request_id)

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        await self.app(scope, receive, send_with_request_id)

    def _get_request_id(self, headers: Headers) -> str:
        client_request_id = headers.get(REQUEST_ID_HEADER)
        if client_request_id is not None and self._CLIENT_REQUEST_ID.fullmatch(client_request_id):
            return client_request_id

        span_context = trace.get_current_span().get_span_context()
        return trace.format_trace_id(span_context.trace_id) if span_context.is_valid else uuid.uuid4().hex
