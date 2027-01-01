import io
from datetime import UTC
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistConfigInput
from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.playlist_discovery_create import CreateDiscoveryPlaylistUseCase
from museflow.domain.entities.user import User
from museflow.domain.enums import GenreTag
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import TrackSource
from museflow.infrastructure.adapters.advisors.openrouter.client import OpenRouterAdvisorAdapter
from museflow.infrastructure.adapters.database.models.llm import LLMUsageModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.track import TrackModel
from museflow.infrastructure.adapters.database.models.track import UserTrackModel
from museflow.infrastructure.adapters.progress.rich import RichProgressAdapter

from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import TrackSkipModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.unit.factories.entities.track import TrackFactory


@pytest.mark.wiremock("openrouter", "spotify")
class TestCreateDiscoveryPlaylistUseCase:
    @pytest.fixture
    def use_case(
        self,
        uow: UnitOfWorkPort,
        spotify_library: ProviderLibraryPort,
        album_cover_cache: AlbumCoverCachePort,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        progress: RichProgressAdapter,
    ) -> CreateDiscoveryPlaylistUseCase:
        return CreateDiscoveryPlaylistUseCase(
            uow=uow,
            provider_library=spotify_library,
            cover_cache=album_cover_cache,
            advisor=openrouter_advisor,
            progress=progress,
        )

    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        use_case: CreateDiscoveryPlaylistUseCase,
        album_cover_cache: AlbumCoverCachePort,
        user: User,
        progress_output: io.StringIO,
    ) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, is_default=True)

        result = await use_case.create_playlist(
            user=user,
            config=CreateDiscoveryPlaylistConfigInput(
                prompt="lo-fi jazz and soul for focus", playlist_limit=2, dry_run=False
            ),
        )

        assert result.playlist is not None
        assert result.playlist.provider_id == "5ta70oLZcXLReU7bEEXQXy"
        assert result.playlist.prompt == "lo-fi jazz and soul for focus"
        assert result.playlist.focus is None
        assert result.playlist.type == PlaylistType.DISCOVERY
        assert result.playlist.reasoning == result.strategy.reasoning
        # One pick of pop, one of rock: a tie, which rock wins as it comes first among the macro genres.
        assert result.playlist.dominant_genre == GenreTag.ROCK
        assert result.strategy.strategy_label == "Progressive Horizons"
        assert result.strategy.suggested_playlist_name == "Sonic Expansion - Progressive Horizons"
        assert result.playlist.title == result.strategy.suggested_playlist_name
        # The picks "1" and "2" are the first two candidates; the made-up id "99" is dropped.
        assert [(track.name, track.album_year) for track in result.tracks] == [
            ("Mi Pueblo", 1988),
            ("Mi Pueblo Natal", 2005),
        ]
        # The search pages hold 8 tracks of the artist, versions of 2 songs.
        output = progress_output.getvalue()
        assert "2 unknown track(s) · 1/1 artists" in output
        assert "2 → 2/2 kept" in output
        assert "Playlist created" in output
        # The covers came with the search: the playlist's are there without asking the provider
        provider_ids = [track.get_provider_id(MusicProvider.SPOTIFY) or "" for track in result.tracks]
        covers = await album_cover_cache.get_many(MusicProvider.SPOTIFY, provider_ids)
        assert list(covers) == provider_ids
        assert all(cover is not None for cover in covers.values())

        stmt = (
            select(TrackModel.name, UserTrackModel.source)
            .join(UserTrackModel, UserTrackModel.track_id == TrackModel.id)
            .where(UserTrackModel.user_id == user.id)
        )
        assert set((await async_session_db.execute(stmt)).all()) == {
            ("Mi Pueblo", TrackSource.DISCOVERY),
            ("Mi Pueblo Natal", TrackSource.DISCOVERY),
        }

        rows = (
            (await async_session_db.execute(select(LLMUsageModel).where(LLMUsageModel.user_id == user.id)))
            .scalars()
            .all()
        )
        assert sorted((row.operation, row.step) for row in rows) == [
            (LLMOperation.DISCOVER, "advisor_artists"),
            (LLMOperation.DISCOVER, "advisor_picks"),
        ]
        assert {(row.profile_id, row.playlist_id) for row in rows} == {(profile_db.id, result.playlist.id)}

    async def test__title(
        self,
        async_session_db: AsyncSession,
        use_case: CreateDiscoveryPlaylistUseCase,
        user: User,
    ) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, is_default=True)

        result = await use_case.create_playlist(
            user=user,
            config=CreateDiscoveryPlaylistConfigInput(title="Friday night", playlist_limit=2),
        )

        assert result.playlist is not None
        assert result.playlist.title == "Friday night"
        playlist_db = (
            await async_session_db.execute(select(PlaylistModel).where(PlaylistModel.id == result.playlist.id))
        ).scalar_one()
        assert playlist_db.title == "Friday night"

    async def test__dry_run(
        self,
        async_session_db: AsyncSession,
        use_case: CreateDiscoveryPlaylistUseCase,
        user: User,
    ) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, is_default=True)

        result = await use_case.create_playlist(
            user=user,
            config=CreateDiscoveryPlaylistConfigInput(playlist_limit=1, dry_run=True),
        )

        assert result.playlist is None
        assert result.title == result.strategy.suggested_playlist_name
        assert len(result.tracks) == 1

        tracks_db = (
            await async_session_db.execute(select(UserTrackModel).where(UserTrackModel.user_id == user.id))
        ).all()
        assert tracks_db == []
        rows = (
            (await async_session_db.execute(select(LLMUsageModel).where(LLMUsageModel.user_id == user.id)))
            .scalars()
            .all()
        )
        assert {(row.profile_id, row.playlist_id) for row in rows} == {(profile_db.id, None)}

    async def test__known_tracks__not_offered(
        self,
        use_case: CreateDiscoveryPlaylistUseCase,
        album_cover_cache: AlbumCoverCachePort,
        user: User,
        progress_output: io.StringIO,
    ) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, is_default=True)
        known = TrackFactory.build(name="Mi Pueblo", artists=["Grupo Niche"])
        await UserTrackModelFactory.create_async(user_id=user.id, fingerprint=known.fingerprint)

        result = await use_case.create_playlist(
            user=user,
            config=CreateDiscoveryPlaylistConfigInput(playlist_limit=1, dry_run=True),
        )

        # The only candidate left gets the id "1": the picks "2" and "99" point at nothing.
        assert [track.name for track in result.tracks] == ["Mi Pueblo Natal"]
        output = progress_output.getvalue()
        assert "1 unknown track(s) · 1/1 artists" in output
        assert "1 → 1/1 kept" in output
        # Only the candidates' covers are kept: not the known track's, the first result of the search
        candidate_id = result.tracks[0].get_provider_id(MusicProvider.SPOTIFY) or ""
        covers = await album_cover_cache.get_many(MusicProvider.SPOTIFY, ["30xocklvViCtxktihAEZM8", candidate_id])
        assert list(covers) == [candidate_id]

    async def test__rejected_tracks__not_offered(
        self,
        use_case: CreateDiscoveryPlaylistUseCase,
        user: User,
        progress_output: io.StringIO,
    ) -> None:
        """A track skipped again and again, though never played, is as known as one of the library."""
        await TasteProfileModelFactory.create_async(user_id=user.id, is_default=True)
        rejected = TrackFactory.build(name="Mi Pueblo", artists=["Grupo Niche"])
        track_db = await TrackModelFactory.create_async(fingerprint=rejected.fingerprint)
        for day, hour in [(1, 10), (1, 11), (2, 10)]:
            await TrackSkipModelFactory.create_async(
                user_id=user.id, track_id=track_db.id, skipped_at=datetime(2024, 1, day, hour, tzinfo=UTC)
            )

        result = await use_case.create_playlist(
            user=user,
            config=CreateDiscoveryPlaylistConfigInput(playlist_limit=1, dry_run=True),
        )

        assert [track.name for track in result.tracks] == ["Mi Pueblo Natal"]
        output = progress_output.getvalue()
        assert "1 unknown track(s) · 1/1 artists" in output

    async def test__known_tracks__other_credits__not_offered(
        self,
        use_case: CreateDiscoveryPlaylistUseCase,
        user: User,
        progress_output: io.StringIO,
    ) -> None:
        """A song the library credits in another order has another fingerprint: caught by its title and artists."""
        await TasteProfileModelFactory.create_async(user_id=user.id, is_default=True)
        known = TrackFactory.build(name="Mi Pueblo", artists=["The Fictional Orchestra", "Grupo Niche"])
        await UserTrackModelFactory.create_async(user_id=user.id, fingerprint=known.fingerprint, artists=known.artists)

        result = await use_case.create_playlist(
            user=user,
            config=CreateDiscoveryPlaylistConfigInput(playlist_limit=1, dry_run=True),
        )

        assert [track.name for track in result.tracks] == ["Mi Pueblo Natal"]
        output = progress_output.getvalue()
        assert "1 unknown track(s) · 1/1 artists" in output
        assert "1 → 1/1 kept" in output
