from collections.abc import Iterable
from unittest import mock

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.infrastructure.adapters.database.models import UserTrackModel
from museflow.infrastructure.adapters.providers.spotify.library import SpotifyLibraryAdapter
from museflow.infrastructure.entrypoints.cli.commands.rate.playlist import rate_playlist_logic
from museflow.infrastructure.entrypoints.cli.commands.rate.playlist import rate_playlist_reset_logic

from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory


class TestRatePlaylistLogic:
    @pytest.fixture
    def mock_play_track(self) -> Iterable[mock.AsyncMock]:
        with mock.patch.object(SpotifyLibraryAdapter, "play_track", new_callable=mock.AsyncMock) as patched:
            yield patched

    @pytest.fixture
    def mock_pause_playback(self) -> Iterable[mock.AsyncMock]:
        with mock.patch.object(SpotifyLibraryAdapter, "pause_playback", new_callable=mock.AsyncMock) as patched:
            yield patched

    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        mock_typer_prompt: mock.Mock,
        mock_typer_confirm: mock.Mock,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, user_track_ids=[user_track_db.id])
        mock_typer_prompt.return_value = "8"
        mock_typer_confirm.return_value = False

        await rate_playlist_logic(email=user.email, playlist_id=playlist_db.id)

        stmt = select(UserTrackModel).where(UserTrackModel.id == user_track_db.id)
        updated = (await async_session_db.execute(stmt)).scalar_one()
        assert updated.score == 8

    async def test__no_playlist_id__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        mock_typer_prompt: mock.Mock,
        mock_typer_confirm: mock.Mock,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=TrackSource.DISCOVERY, score=None
        )
        mock_typer_prompt.return_value = "6"
        mock_typer_confirm.return_value = False

        await rate_playlist_logic(email=user.email, playlist_id=None)

        stmt = select(UserTrackModel).where(UserTrackModel.id == user_track_db.id)
        updated = (await async_session_db.execute(stmt)).scalar_one()
        assert updated.score == 6

    async def test__nominal__play(
        self,
        async_session_db: AsyncSession,
        user: User,
        auth_token: OAuthProviderUserToken,
        mock_typer_prompt: mock.Mock,
        mock_typer_confirm: mock.Mock,
        mock_play_track: mock.AsyncMock,
        mock_pause_playback: mock.AsyncMock,
    ) -> None:
        track_db = await TrackModelFactory.create_async()
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id, track_id=track_db.id)
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, user_track_ids=[user_track_db.id])
        mock_typer_prompt.return_value = "8"
        mock_typer_confirm.return_value = False

        await rate_playlist_logic(email=user.email, playlist_id=playlist_db.id, provider=MusicProvider.SPOTIFY)

        mock_play_track.assert_awaited_once_with(track_db.provider_links[0]["provider_id"], position_ms=0)
        mock_pause_playback.assert_awaited_once_with()

        stmt = select(UserTrackModel).where(UserTrackModel.id == user_track_db.id)
        updated = (await async_session_db.execute(stmt)).scalar_one()
        assert updated.score == 8


class TestRatePlaylistResetLogic:
    async def test__nominal(self, async_session_db: AsyncSession, user: User) -> None:
        discovery_dbs = [
            await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.DISCOVERY, score=score)
            for score in (4, 9)
        ]
        history_db = await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY, score=7)

        count = await rate_playlist_reset_logic(email=user.email)

        assert count == 2
        stmt = select(UserTrackModel.id, UserTrackModel.score).where(UserTrackModel.user_id == user.id)
        scores = {track_id: score for track_id, score in (await async_session_db.execute(stmt)).all()}
        assert all(scores[user_track_db.id] is None for user_track_db in discovery_dbs)
        assert scores[history_db.id] == 7
