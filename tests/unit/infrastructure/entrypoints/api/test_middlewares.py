from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace import TracerProvider

from museflow.infrastructure.entrypoints.api.middlewares import RequestIdMiddleware


class TestRequestIdMiddleware:
    def test__span_attribute(self) -> None:
        app = FastAPI()
        app.add_middleware(RequestIdMiddleware)
        client = TestClient(app)

        with TracerProvider().get_tracer("tests").start_as_current_span("request") as span:
            response = client.get("/", headers={"X-Request-ID": "web-1a2b"})

        assert response.headers["X-Request-ID"] == "web-1a2b"
        assert isinstance(span, ReadableSpan)
        assert span.attributes == {"request.id": "web-1a2b"}

    async def test__lifespan__passed_through(self) -> None:
        app = mock.AsyncMock()
        scope = {"type": "lifespan"}
        receive = mock.AsyncMock()
        send = mock.AsyncMock()

        await RequestIdMiddleware(app)(scope, receive, send)

        app.assert_awaited_once_with(scope, receive, send)
