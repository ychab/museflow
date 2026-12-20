import base64
import json
import re
from collections.abc import Iterator
from typing import Any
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
    assert "PATCH" in response.headers["Access-Control-Allow-Methods"]
    assert "X-Request-ID" in response.headers["Access-Control-Allow-Headers"]
    # The request ID middleware sits outside the CORS one
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])


async def test__cors__exposed(async_client: AsyncClient) -> None:
    response = await async_client.get(app.url_path_for("health_check"), headers={"Origin": "http://127.0.0.1:3000"})

    assert "X-Request-ID" in response.headers["Access-Control-Expose-Headers"]


# PostgreSQL stores neither: a text that finds something is refused with a clean answer, before any query
@pytest.mark.parametrize("char", [r"\u0000", r"\ud800"], ids=["nul", "lone_surrogate"])
@pytest.mark.parametrize(
    ("route", "path_params", "body"),
    [
        pytest.param("playlist_history_create", {}, '{"artist_name": "a%sb"}', id="history_artist"),
        pytest.param("blacklist_artist_add", {}, '{"artist_name": "a%sb"}', id="blacklist_artist"),
        pytest.param("blacklist_track_add", {}, '{"name": "a%sb", "artist_name": "Artist"}', id="blacklist_track"),
        pytest.param(
            "provider_connect_complete", {"provider": "spotify"}, '{"code": "c", "state": "a%sb"}', id="oauth_state"
        ),
    ],
)
async def test__free_text__body__unstorable(
    route: str,
    path_params: dict[str, str],
    body: str,
    char: str,
    access_token: str,
    async_client: AsyncClient,
) -> None:
    response = await async_client.post(
        app.url_path_for(route, **path_params),
        content=body % char,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["code"] == "validation_error"


# A query and a form are percent-encoded UTF-8, which holds no surrogate: the NUL alone gets through
@pytest.mark.parametrize(
    ("route", "params"),
    [
        pytest.param("track_search", {"provider": "spotify", "name": "a\x00b"}, id="search_name"),
        pytest.param("track_search", {"provider": "spotify", "artist": "a\x00b"}, id="search_artist"),
        pytest.param("track_unrated_list", {"source": "history", "artist": "a\x00b"}, id="unrated_artist"),
    ],
)
async def test__free_text__query__unstorable(
    route: str,
    params: dict[str, Any],
    access_token: str,
    async_client: AsyncClient,
) -> None:
    response = await async_client.get(app.url_path_for(route), params=params)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["errors"][0]["msg"] == "Text should not contain a NUL or a broken character"


async def test__free_text__login__unstorable(async_client: AsyncClient) -> None:
    response = await async_client.post(
        app.url_path_for("user_login"), data={"username": "user\x00@example.com", "password": "password"}
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


@pytest.mark.parametrize("name", ["a\x00b", "a\ud800b"], ids=["nul", "lone_surrogate"])
async def test__free_text__cursor__unstorable(name: str, access_token: str, async_client: AsyncClient) -> None:
    key = {"name": name, "id": "6f1c1c3e-3a0f-4a53-9d39-0d8f4b7a2f10"}
    cursor = base64.urlsafe_b64encode(json.dumps(key).encode()).decode()

    response = await async_client.get(
        app.url_path_for("track_search"), params={"provider": "spotify", "cursor": cursor}
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["code"] == "track_cursor_invalid"
