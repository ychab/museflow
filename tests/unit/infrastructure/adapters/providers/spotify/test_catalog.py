from datetime import datetime
from datetime import timedelta
from unittest import mock

import pytest
from time_machine import TimeMachineFixture

from museflow.infrastructure.adapters.providers.spotify.catalog import SpotifyAppToken
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyToken


@pytest.fixture
def mock_oauth_client() -> mock.AsyncMock:
    oauth_client = mock.AsyncMock(spec=SpotifyOAuthAdapter)
    oauth_client.request_app_token.side_effect = lambda: SpotifyToken(
        token_type="Bearer", access_token="app-token", expires_in=3600
    )
    return oauth_client


class TestSpotifyAppToken:
    async def test__get__about_to_expire(
        self,
        mock_oauth_client: mock.AsyncMock,
        frozen_time: datetime,
        time_machine: TimeMachineFixture,
    ) -> None:
        app_token = SpotifyAppToken(buffer_seconds=300)
        first = await app_token.get(mock_oauth_client)

        # Inside the buffer of a token valid an hour
        time_machine.shift(timedelta(seconds=3_400))
        second = await app_token.get(mock_oauth_client)

        assert first is not second
        assert mock_oauth_client.request_app_token.await_count == 2

    async def test__discard__replaced(self, mock_oauth_client: mock.AsyncMock) -> None:
        app_token = SpotifyAppToken(buffer_seconds=300)
        stale = await app_token.get(mock_oauth_client)
        app_token.discard(stale)
        fresh = await app_token.get(mock_oauth_client)

        # Another call already replaced it: the fresh token stays
        app_token.discard(stale)

        assert await app_token.get(mock_oauth_client) is fresh
