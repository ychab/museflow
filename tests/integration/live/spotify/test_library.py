import json
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

import pytest

from museflow import __project_name__
from museflow.application.mappers.auth import to_auth_token_create_input
from museflow.application.ports.providers.oauth import ProviderOAuthPort
from museflow.application.ports.repositories.auth import OAuthProviderTokenRepository
from museflow.application.ports.security import TokenCipherPort
from museflow.domain.entities.track import Track
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.infrastructure.adapters.database.unit_of_work import SQLUnitOfWork
from museflow.infrastructure.adapters.providers.spotify.library import SpotifyLibraryAdapter
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_track
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyPage
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyTrack
from museflow.infrastructure.adapters.providers.spotify.session import SpotifyOAuthSessionClient
from museflow.infrastructure.entrypoints.wiring import Wiring

from tests import ASSETS_DIR


@pytest.mark.spotify_live
class TestSpotifyLibraryLive:
    """
    Live integration tests against the real Spotify API.

    These tests verify that the Spotify API contract hasn't changed and that our
    Client Adapter correctly handles real-world responses.

    Requirements:
        - A valid `SPOTIFY_REFRESH_TOKEN` provided via CLI flag or env var.
        - Real `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET` configured.
        - Network access to api.spotify.com.

    Warning:
        These tests are slow and depend on external services. They are NOT run by default.

    To run them manually:
    * run the database
    * connect a user account with Spotify and manually copy its real refresh token from the DB

    Then execute:
    > export SPOTIFY_CLIENT_ID=<REAL_CLIENT_ID> SPOTIFY_CLIENT_SECRET=<REAL_CLIENT_SECRET>
    > uv run pytest ./tests/integration/live/spotify --spotify-refresh-token=<REFRESH_TOKEN> --no-cov
    """

    @pytest.fixture
    def spotify_refresh_token(self, request: pytest.FixtureRequest) -> str:
        token = request.config.getoption("--spotify-refresh-token")

        if not token:
            pytest.skip("Skipping live Spotify tests (missing token)")

        return str(token)

    @pytest.fixture
    async def spotify_oauth_live(self, wiring: Wiring) -> AsyncGenerator[ProviderOAuthPort]:
        async with wiring.build_provider_oauth(MusicProvider.SPOTIFY) as client:
            yield client

    @pytest.fixture
    async def spotify_session_live(
        self,
        user: User,
        auth_token_repository: OAuthProviderTokenRepository,
        uow_session_factory: async_sessionmaker[AsyncSession],
        token_cipher: TokenCipherPort,
        spotify_refresh_token: str,
        spotify_oauth_live: SpotifyOAuthAdapter,
    ) -> SpotifyOAuthSessionClient:
        token_payload = await spotify_oauth_live.refresh_access_token(spotify_refresh_token)

        auth_token = await auth_token_repository.upsert(
            user_id=user.id,
            provider=MusicProvider.SPOTIFY,
            auth_token_in=to_auth_token_create_input(token_payload),
        )

        return SpotifyOAuthSessionClient(
            user=user,
            auth_token=auth_token,
            uow=SQLUnitOfWork(uow_session_factory, token_cipher),
            oauth_client=spotify_oauth_live,
        )

    @pytest.fixture
    def spotify_library_live(
        self,
        user: User,
        spotify_session_live: SpotifyOAuthSessionClient,
    ) -> SpotifyLibraryAdapter:
        return SpotifyLibraryAdapter(user=user, session_client=spotify_session_live)

    @pytest.fixture
    def tracks(self, user: User) -> list[Track]:
        filepath = ASSETS_DIR / "wiremock" / "spotify" / "__files" / "top_tracks_page_1.json"
        top_tracks_response = json.loads(filepath.read_text())
        top_track_page = SpotifyPage[SpotifyTrack].model_validate(top_tracks_response)

        return [
            to_domain_track(SpotifyTrack.model_validate(item), user_id=user.id) for item in top_track_page.items[:3]
        ]

    async def test__search(self, spotify_library_live: SpotifyLibraryAdapter) -> None:
        tracks = await spotify_library_live.search_artist_tracks(artist="Grupo Niche", max_pages=1)
        assert len(tracks) > 0

    async def test__playlist_create(
        self,
        spotify_library_live: SpotifyLibraryAdapter,
        tracks: list[Track],
    ) -> None:
        playlist = await spotify_library_live.create_playlist(
            name=f"[{__project_name__}] - LIVE INTEGRATION TEST",
            type=PlaylistType.DISCOVERY,
            tracks=tracks,
        )
        assert playlist.id is not None
        assert playlist.provider == MusicProvider.SPOTIFY
        assert playlist.provider_id is not None
