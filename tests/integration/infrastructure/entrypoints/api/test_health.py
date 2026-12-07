import logging

from fastapi import status
from httpx import AsyncClient

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

import pytest

from museflow.infrastructure.entrypoints.api.main import app


class TestHealthCheck:
    async def test__healthy(self, async_client: AsyncClient) -> None:
        url = app.url_path_for("health_check")
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_200_OK

        response_data = response.json()
        assert response_data == {
            "status": "healthy",
            "database": "connected",
        }

    async def test__unhealthy(
        self,
        unavailable_session_factory: async_sessionmaker[AsyncSession],
        async_client: AsyncClient,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        url = app.url_path_for("health_check")
        with caplog.at_level(logging.WARNING):
            response = await async_client.get(url)

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE

        response_data = response.json()
        assert response_data == {
            "status": "unhealthy",
            "database": "unavailable",
        }

        [record] = caplog.records
        assert record.getMessage().startswith("Health check failed, the database is unreachable: ")
        assert record.exc_info is None
