from concurrent.futures import Executor
from unittest import mock

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

import pytest
from redis.asyncio import Redis

from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.infrastructure.adapters.providers.spotify.library import SpotifyLibraryAdapter
from museflow.infrastructure.entrypoints.wiring import Wiring
from museflow.infrastructure.settings.spotify import spotify_settings
from museflow.infrastructure.settings.web_push import web_push_settings

from tests.unit.factories.entities.auth import OAuthProviderUserTokenFactory


@pytest.fixture
def wiring() -> Wiring:
    return Wiring(mock.Mock(spec=async_sessionmaker[AsyncSession]), mock.Mock(spec=Redis), mock.Mock(spec=Executor))


class TestBuildProviderOAuth:
    async def test__unknown(self, wiring: Wiring) -> None:
        with pytest.raises(ValueError, match="Unknown provider: FOO"):
            async with wiring.build_provider_oauth(provider="FOO"):  # type: ignore[arg-type]
                pass


class TestBuildProviderLibrary:
    async def test__auth_token_not_found(
        self,
        wiring: Wiring,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_auth_token_repository: mock.AsyncMock,
    ) -> None:
        mock_auth_token_repository.get.return_value = None

        with pytest.raises(ProviderAuthTokenNotFoundError, match="No spotify auth token found"):
            async with wiring.build_provider_library(MusicProvider.SPOTIFY, user=user, uow=mock_uow):
                pass

    async def test__unknown(
        self,
        wiring: Wiring,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_auth_token_repository: mock.AsyncMock,
    ) -> None:
        mock_auth_token_repository.get.return_value = OAuthProviderUserTokenFactory.build(user_id=user.id)

        with pytest.raises(ValueError, match="Unknown provider: FOO"):
            async with wiring.build_provider_library("FOO", user=user, uow=mock_uow):  # type: ignore[arg-type]
                pass

    @pytest.mark.parametrize(
        ("interactive", "expected_max_retry_wait", "expected_total_timeout"),
        [
            pytest.param(
                True,
                spotify_settings.INTERACTIVE_MAX_RETRY_WAIT,
                spotify_settings.INTERACTIVE_TIMEOUT,
                id="interactive",
            ),
            pytest.param(False, spotify_settings.HTTP_MAX_RETRY_WAIT, None, id="background"),
        ],
    )
    async def test__interactive__limits(
        self,
        interactive: bool,
        expected_max_retry_wait: int,
        expected_total_timeout: float | None,
        wiring: Wiring,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_auth_token_repository: mock.AsyncMock,
    ) -> None:
        mock_auth_token_repository.get.return_value = OAuthProviderUserTokenFactory.build(user_id=user.id)

        async with wiring.build_provider_library(
            MusicProvider.SPOTIFY, user=user, uow=mock_uow, interactive=interactive
        ) as provider_library:
            assert isinstance(provider_library, SpotifyLibraryAdapter)
            oauth_client = provider_library.session_client.oauth_client
            assert oauth_client.max_retry_wait == expected_max_retry_wait
            assert oauth_client.total_timeout == expected_total_timeout


class TestBuildProviderCatalog:
    async def test__unknown(self, wiring: Wiring) -> None:
        with pytest.raises(ValueError, match="Unknown provider: FOO"):
            async with wiring.build_provider_catalog(provider="FOO"):  # type: ignore[arg-type]
                pass


class TestBuildStreamingHistory:
    def test__unknown(self, wiring: Wiring) -> None:
        with pytest.raises(ValueError, match="Unknown provider: FOO"):
            wiring.build_streaming_history(provider="FOO")  # type: ignore[arg-type]


class TestBuildPushSender:
    def test__not_configured(self, wiring: Wiring, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(web_push_settings, "VAPID_PRIVATE_KEY", None)

        assert wiring.build_push_sender() is None
