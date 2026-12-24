import asyncio
import logging
import uuid
from dataclasses import replace
from datetime import datetime
from datetime import timedelta
from typing import Any
from unittest import mock

import httpx

import pytest

from museflow.application.inputs.auth import OAuthProviderUserTokenUpdateInput
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.value_objects.auth import OAuthProviderTokenPayload
from museflow.infrastructure.adapters.http import RateLimitRetry
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyTokenExpiredError
from museflow.infrastructure.adapters.providers.spotify.session import SpotifyOAuthSessionClient

from tests.unit.factories.entities.auth import OAuthProviderUserTokenFactory
from tests.unit.factories.value_objects.auth import OAuthProviderTokenPayloadFactory


class TestSpotifyOAuthSessionClient:
    """
    These unit tests are focus on concurrency control (locking, race conditions)
    and internal logic flow (Proactive vs Reactive triggers).
    """

    @pytest.fixture
    def session_client(
        self,
        user: User,
        auth_token: OAuthProviderUserToken,
        mock_uow: mock.AsyncMock,
        mock_provider_oauth: mock.AsyncMock,
    ) -> SpotifyOAuthSessionClient:
        return SpotifyOAuthSessionClient(
            user=user,
            auth_token=auth_token,
            uow=mock_uow,
            oauth_client=mock_provider_oauth,
        )

    @pytest.fixture
    def auth_token_expired(
        self,
        frozen_time: datetime,
        session_client: SpotifyOAuthSessionClient,
    ) -> OAuthProviderUserToken:
        return OAuthProviderUserTokenFactory.build(
            token_expires_at=frozen_time - timedelta(seconds=session_client.token_buffer_seconds + 20),
        )

    @pytest.fixture
    def mock_auth_token_update(
        self,
        mock_auth_token_repository: mock.AsyncMock,
        auth_token: OAuthProviderUserToken,
    ) -> mock.AsyncMock:
        """Returns the refreshed token, as the database does when no other session replaced it."""

        async def update(
            *,
            user_id: uuid.UUID,
            provider: MusicProvider,
            auth_token_in: OAuthProviderUserTokenUpdateInput,
            expected_token_access: str,
        ) -> OAuthProviderUserToken:
            return replace(auth_token, **auth_token_in.model_dump(exclude_none=True))

        mock_update: mock.AsyncMock = mock_auth_token_repository.update
        mock_update.side_effect = update
        return mock_update

    async def test__execute__proactive_refresh_fails(
        self,
        session_client: SpotifyOAuthSessionClient,
        mock_provider_oauth: mock.AsyncMock,
        auth_token_expired: OAuthProviderUserToken,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        session_client.auth_token = auth_token_expired
        mock_provider_oauth.refresh_access_token.side_effect = httpx.ConnectError("unreachable")

        with (
            caplog.at_level(logging.WARNING),
            pytest.raises(ProviderRequestError, match="Spotify token refresh failed"),
        ):
            await session_client.execute("GET", "/test")

        assert "Spotify token refresh failed: ConnectError" in caplog.messages
        mock_provider_oauth.make_api_call.assert_not_called()

    async def test__refresh_token_safely__reactive_skip(
        self,
        session_client: SpotifyOAuthSessionClient,
        mock_provider_oauth: mock.AsyncMock,
        mock_auth_token_repository: mock.AsyncMock,
        auth_token: OAuthProviderUserToken,
    ) -> None:
        session_client.auth_token = auth_token
        stale_token = "OLD_TOKEN_123"

        await session_client._refresh_token_safely(stale_access_token=stale_token)

        mock_provider_oauth.refresh_access_token.assert_not_called()
        mock_auth_token_repository.update.assert_not_called()

    async def test__concurrency__proactive_double_check_locking(
        self,
        session_client: SpotifyOAuthSessionClient,
        mock_provider_oauth: mock.AsyncMock,
        mock_auth_token_update: mock.AsyncMock,
        auth_token_expired: OAuthProviderUserToken,
        token_payload: OAuthProviderTokenPayload,
    ) -> None:
        session_client.auth_token = auth_token_expired

        async def slow_refresh(refresh_token: str) -> OAuthProviderTokenPayload:
            await asyncio.sleep(0.05)
            return token_payload

        mock_provider_oauth.refresh_access_token.side_effect = slow_refresh
        mock_provider_oauth.make_api_call.return_value = {}

        async with asyncio.TaskGroup() as tg:
            for _ in range(10):
                tg.create_task(session_client.execute("GET", "/test"))

        mock_provider_oauth.refresh_access_token.assert_called_once()
        mock_auth_token_update.assert_called_once()

        assert mock_provider_oauth.make_api_call.call_count == 10
        for i, call in enumerate(mock_provider_oauth.make_api_call.call_args_list):
            assert call.kwargs["token_payload"].access_token == token_payload.access_token, i

    async def test__concurrency__reactive_refresh_locking(
        self,
        frozen_time: datetime,
        session_client: SpotifyOAuthSessionClient,
        mock_provider_oauth: mock.AsyncMock,
        mock_auth_token_update: mock.AsyncMock,
        auth_token: OAuthProviderUserToken,
    ) -> None:
        """
        Test locking when multiple requests hit 401 simultaneously.
        """
        session_client.auth_token = auth_token
        new_token_payload = OAuthProviderTokenPayloadFactory.build(
            expires_at=auth_token.token_expires_at + timedelta(seconds=3600)
        )

        async def slow_refresh(refresh_token: str) -> OAuthProviderTokenPayload:
            await asyncio.sleep(0.05)
            return new_token_payload

        mock_provider_oauth.refresh_access_token.side_effect = slow_refresh

        async def mock_api_call(
            method: str,
            endpoint: str,
            *,
            token_payload: OAuthProviderTokenPayload,
            params: dict[str, Any] | None,
            json_data: dict[str, Any] | None,
            ignored_status_codes: frozenset[int] | None,
        ) -> dict[str, Any]:
            # If using the NEW token -> Success
            if token_payload.access_token == new_token_payload.access_token:
                return {}

            # If using the OLD token (auth_token) -> 401
            raise SpotifyTokenExpiredError()

        mock_provider_oauth.make_api_call.side_effect = mock_api_call

        async with asyncio.TaskGroup() as tg:
            for _ in range(10):
                tg.create_task(session_client.execute("GET", "/test"))

        mock_provider_oauth.refresh_access_token.assert_called_once()
        assert mock_provider_oauth.make_api_call.call_count == 20  # 10 (initial failures) + 10 (retries)

    async def test__execute__rate_limit_on_first_call(
        self,
        session_client: SpotifyOAuthSessionClient,
        mock_provider_oauth: mock.AsyncMock,
    ) -> None:
        mock_provider_oauth.make_api_call.side_effect = RateLimitRetry(delay=1)

        with pytest.raises(ProviderRateLimitExceededError):
            await session_client.execute("GET", "/test")

        assert mock_provider_oauth.make_api_call.call_count == 1

    async def test__execute__rate_limit_after_token_refresh(
        self,
        session_client: SpotifyOAuthSessionClient,
        mock_provider_oauth: mock.AsyncMock,
        token_payload: OAuthProviderTokenPayload,
    ) -> None:
        mock_provider_oauth.make_api_call.side_effect = [SpotifyTokenExpiredError(), RateLimitRetry(delay=1)]
        mock_provider_oauth.refresh_access_token.return_value = token_payload

        with pytest.raises(ProviderRateLimitExceededError):
            await session_client.execute("GET", "/test")

        assert mock_provider_oauth.make_api_call.call_count == 2

    async def test__execute__http_error(
        self,
        session_client: SpotifyOAuthSessionClient,
        mock_provider_oauth: mock.AsyncMock,
    ) -> None:
        mock_provider_oauth.make_api_call.side_effect = httpx.ConnectError("unreachable")

        with pytest.raises(ProviderRequestError, match="Spotify GET /test failed"):
            await session_client.execute("GET", "/test")

    async def test__execute__http_error_after_token_refresh(
        self,
        session_client: SpotifyOAuthSessionClient,
        mock_provider_oauth: mock.AsyncMock,
        token_payload: OAuthProviderTokenPayload,
    ) -> None:
        mock_provider_oauth.make_api_call.side_effect = [SpotifyTokenExpiredError(), httpx.ConnectError("unreachable")]
        mock_provider_oauth.refresh_access_token.return_value = token_payload

        with pytest.raises(ProviderRequestError):
            await session_client.execute("GET", "/test")
