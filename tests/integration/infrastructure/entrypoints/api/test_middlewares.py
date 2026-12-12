import re

from fastapi import status
from httpx import AsyncClient

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from museflow.infrastructure.entrypoints.api.const import API_V1_PREFIX
from museflow.infrastructure.entrypoints.api.main import app


class TestRequestIdMiddleware:
    async def test__nominal(self, async_client: AsyncClient) -> None:
        response = await async_client.get(app.url_path_for("health_check"))

        assert response.status_code == status.HTTP_200_OK
        assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])

    async def test__error(self, async_client: AsyncClient) -> None:
        response = await async_client.get(f"{API_V1_PREFIX}/unknown")

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])

    async def test__trace_id(self, async_client: AsyncClient) -> None:
        with TracerProvider().get_tracer("tests").start_as_current_span("request") as span:
            response = await async_client.get(app.url_path_for("health_check"))

        assert response.headers["X-Request-ID"] == trace.format_trace_id(span.get_span_context().trace_id)

    async def test__client_request_id(self, async_client: AsyncClient) -> None:
        response = await async_client.get(app.url_path_for("health_check"), headers={"X-Request-ID": "web-1a2b.3c_4"})

        assert response.headers["X-Request-ID"] == "web-1a2b.3c_4"

    @pytest.mark.parametrize("client_request_id", ["web 1a2b", "web{1a2b}", "a" * 129, ""])
    async def test__client_request_id__malformed(self, async_client: AsyncClient, client_request_id: str) -> None:
        response = await async_client.get(
            app.url_path_for("health_check"),
            headers={"X-Request-ID": client_request_id},
        )

        assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])

    async def test__cors_preflight(self, async_client: AsyncClient) -> None:
        response = await async_client.options(
            app.url_path_for("health_check"),
            headers={
                "Origin": "http://127.0.0.1:3000",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-Request-ID",
            },
        )

        assert response.status_code == status.HTTP_200_OK
        assert "X-Request-ID" in response.headers["Access-Control-Allow-Headers"]
        assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])

    async def test__cors__exposed(self, async_client: AsyncClient) -> None:
        response = await async_client.get(
            app.url_path_for("health_check"), headers={"Origin": "http://127.0.0.1:3000"}
        )

        assert "X-Request-ID" in response.headers["Access-Control-Expose-Headers"]
