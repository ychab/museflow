import re
from collections.abc import Iterator
from unittest import mock

from fastapi import status
from httpx import AsyncClient

from sqlalchemy.ext.asyncio import AsyncEngine

import pytest
from redis.asyncio import Redis

from museflow.infrastructure.entrypoints.api.main import app
from museflow.infrastructure.entrypoints.api.main import lifespan
from museflow.infrastructure.entrypoints.wiring import Wiring
from museflow.infrastructure.settings.app import app_settings


@pytest.fixture
def mock_engine() -> Iterator[mock.AsyncMock]:
    engine = mock.AsyncMock(spec=AsyncEngine)
    with mock.patch("museflow.infrastructure.entrypoints.wiring.create_engine_from_settings", return_value=engine):
        yield engine


@pytest.fixture
def mock_redis_client() -> Iterator[mock.AsyncMock]:
    redis_client = mock.AsyncMock(spec=Redis)
    with mock.patch(
        "museflow.infrastructure.entrypoints.wiring.create_redis_client_from_settings",
        return_value=redis_client,
    ):
        yield redis_client


async def test__lifespan_configures_loggers(mock_api_logger: mock.Mock, mock_engine: mock.AsyncMock) -> None:
    async with lifespan(app):
        pass

    mock_api_logger.assert_called_once_with(
        level=app_settings.LOG_LEVEL_API,
        third_party_level=app_settings.LOG_LEVEL_THIRD_PARTY,
        handlers=app_settings.LOG_HANDLERS_API,
    )


async def test__lifespan_opens_the_wiring(
    mock_api_logger: mock.Mock,
    mock_engine: mock.AsyncMock,
    mock_redis_client: mock.AsyncMock,
) -> None:
    async with lifespan(app):
        assert isinstance(app.state.wiring, Wiring)
        assert app.state.wiring.session_factory.kw["bind"] is mock_engine
        mock_engine.dispose.assert_not_awaited()
        mock_redis_client.aclose.assert_not_awaited()

    mock_engine.dispose.assert_awaited_once()
    mock_redis_client.aclose.assert_awaited_once()


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
async def test__api_docs__disabled__not_found(async_client: AsyncClient, path: str) -> None:
    response = await async_client.get(path)

    assert response.status_code == status.HTTP_404_NOT_FOUND


async def test__cors__preflight(async_client: AsyncClient) -> None:
    response = await async_client.options(
        app.url_path_for("user_me_update"),
        headers={
            "Origin": "http://127.0.0.1:3000",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "X-Request-ID",
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.headers["Access-Control-Allow-Origin"] == "http://127.0.0.1:3000"
    assert "PATCH" in response.headers["Access-Control-Allow-Methods"]
    assert "X-Request-ID" in response.headers["Access-Control-Allow-Headers"]
    # The request ID middleware sits outside the CORS one
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])


async def test__cors__preflight__origin_not_listed(async_client: AsyncClient) -> None:
    response = await async_client.options(
        app.url_path_for("user_me_update"),
        headers={"Origin": "http://127.0.0.1:4000", "Access-Control-Request-Method": "PATCH"},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Access-Control-Allow-Origin" not in response.headers


async def test__cors__exposed(async_client: AsyncClient) -> None:
    response = await async_client.get(app.url_path_for("health_check"), headers={"Origin": "http://127.0.0.1:3000"})

    assert "X-Request-ID" in response.headers["Access-Control-Expose-Headers"]
