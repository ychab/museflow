from datetime import UTC
from datetime import datetime
from decimal import Decimal

import pytest

from museflow.application.inputs.enrich import EnrichmentEntryInput
from museflow.application.inputs.playlist import PlaylistEntryInput
from museflow.application.inputs.track import ProviderLinkEntryInput
from museflow.application.inputs.track import TrackEntryInput
from museflow.application.ports.repositories.llm import LLMUsageRepository
from museflow.application.ports.repositories.playlist import PlaylistRepository
from museflow.application.ports.repositories.track import TrackRepository
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.llm_usage_export import export_llm_usage
from museflow.application.use_cases.llm_usage_import import import_llm_usage
from museflow.application.use_cases.playlist_export import export_playlists
from museflow.application.use_cases.playlist_import import import_playlists
from museflow.application.use_cases.track_enrichment_export import export_enrichment
from museflow.application.use_cases.track_enrichment_import import import_enrichment
from museflow.domain.entities.user import User
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import TrackSource

from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.unit.factories.entities.llm import LLMUsageRecordFactory
from tests.unit.factories.entities.playlist import PlaylistFactory
from tests.unit.factories.value_objects.llm import LLMUsageFactory


class TestImportPlaylistsUseCase:
    @pytest.fixture
    def track_entry(self) -> TrackEntryInput:
        return TrackEntryInput(
            fingerprint="fictional song|fictional artist",
            name="Fictional Song",
            artists=["Fictional Artist"],
            album_name="Fictional Album",
            source=TrackSource.DISCOVERY,
            provider_links=[ProviderLinkEntryInput(provider=MusicProvider.SPOTIFY, provider_id="track-id")],
        )

    @pytest.fixture
    def entry(self, track_entry: TrackEntryInput) -> PlaylistEntryInput:
        return PlaylistEntryInput(
            provider=MusicProvider.SPOTIFY,
            provider_id="playlist-id",
            type=PlaylistType.DISCOVERY,
            title="Fictional Playlist",
            profile_name="my-profile",
            created_at=datetime(2026, 1, 15, 10, 30, tzinfo=UTC),
            tracks=[track_entry],
        )

    async def test__round_trip(
        self,
        user: User,
        uow: UnitOfWorkPort,
        playlist_repository: PlaylistRepository,
        track_repository: TrackRepository,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        source_user_db = await UserModelFactory.create_async()
        source_profile_db = await TasteProfileModelFactory.create_async(user_id=source_user_db.id, name="my-profile")
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="my-profile")
        tracks = [
            await UserTrackModelFactory.create_entity_async(
                user_id=source_user_db.id,
                source=TrackSource.DISCOVERY,
                album_name="Fictional Album",
                # Two releases of one song, merged into one track
                provider_links=[
                    {"provider": "spotify", "provider_id": f"single-{i}"},
                    {"provider": "spotify", "provider_id": f"album-{i}"},
                ],
                genres=[GenreTag.ROCK.value],
            )
            for i in range(3)
        ]
        source_playlist = await playlist_repository.create(
            PlaylistFactory.build(
                user_id=source_user_db.id,
                type=PlaylistType.DISCOVERY,
                provider_id="playlist-id",
                snapshot_id="snapshot-id",
                profile_id=source_profile_db.id,
                focus=DiscoveryFocus.EXPANSION,
                dominant_genre=GenreTag.JAZZ,
                created_at=datetime(2026, 1, 15, 10, 30, tzinfo=UTC),
                tracks=[tracks[2], tracks[0], tracks[1]],
            )
        )
        await llm_usage_repository.bulk_create(
            [
                LLMUsageRecordFactory.build(
                    user_id=source_user_db.id,
                    playlist_id=source_playlist.id,
                    usage=LLMUsageFactory.build(cost=Decimal("0.05")),
                )
            ]
        )
        entries = await export_playlists(user_id=source_user_db.id, uow=uow)
        enrichment_entries = [
            EnrichmentEntryInput(fingerprint=track.fingerprint, genres=track.genres)
            for track in await export_enrichment(uow=uow)
        ]
        usage_entries = await export_llm_usage(user_id=source_user_db.id, uow=uow)

        result = await import_playlists(user_id=user.id, entries=entries, uow=uow)
        await import_enrichment(entries=enrichment_entries, uow=uow)
        await import_llm_usage(user_id=user.id, entries=usage_entries, uow=uow)

        assert (result.imported_count, result.skipped_count, result.tracks_created_count) == (1, 0, 3)
        [listed] = await playlist_repository.get_list(user_id=user.id)
        playlist = await playlist_repository.get(user_id=user.id, playlist_id=listed.id)
        assert playlist is not None
        assert playlist.id != source_playlist.id
        assert playlist.profile_id == profile_db.id
        assert playlist.created_at == datetime(2026, 1, 15, 10, 30, tzinfo=UTC)
        assert (playlist.provider_id, playlist.snapshot_id, playlist.type, playlist.title) == (
            "playlist-id",
            "snapshot-id",
            PlaylistType.DISCOVERY,
            source_playlist.title,
        )
        assert (playlist.prompt, playlist.reasoning, playlist.focus, playlist.dominant_genre) == (
            source_playlist.prompt,
            source_playlist.reasoning,
            DiscoveryFocus.EXPANSION,
            GenreTag.JAZZ,
        )
        source_tracks = [tracks[2].track, tracks[0].track, tracks[1].track]
        fingerprints = [track.fingerprint for track in source_tracks]
        imported_tracks = [user_track.track for user_track in playlist.tracks]
        assert [track.fingerprint for track in imported_tracks] == fingerprints
        assert [(track.name, track.artists, track.album_name, track.provider_links) for track in imported_tracks] == [
            (track.name, track.artists, "Fictional Album", track.provider_links) for track in source_tracks
        ]
        assert [user_track.source for user_track in playlist.tracks] == [TrackSource.DISCOVERY] * 3
        # The tracks recreated get back the tags paid for.
        assert [track.genres for track in imported_tracks] == [[GenreTag.ROCK]] * 3
        # What a discovery reads to exclude the tracks already known.
        known = await track_repository.get_known_identifiers(user_id=user.id, fingerprints=fingerprints)
        assert known.fingerprints == frozenset(fingerprints)
        [usage] = await llm_usage_repository.get_list(user_id=user.id)
        assert usage.playlist_id == playlist.id

    async def test__track_already_there__kept(
        self,
        user: User,
        uow: UnitOfWorkPort,
        track_repository: TrackRepository,
        entry: PlaylistEntryInput,
        track_entry: TrackEntryInput,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(
            user_id=user.id,
            fingerprint=track_entry.fingerprint,
            source=TrackSource.HISTORY,
            score=9,
            rating_skipped=True,
            genres=[GenreTag.ROCK.value],
            locales=["en"],
            played_count=2,
        )

        result = await import_playlists(user_id=user.id, entries=[entry], uow=uow)

        assert (result.imported_count, result.tracks_created_count) == (1, 0)
        [user_track] = await track_repository.get_list(user_id=user.id)
        assert user_track.id == user_track_db.id
        assert (user_track.score, user_track.rating_skipped, user_track.played_count) == (9, True, 2)
        assert (user_track.track.genres, user_track.track.locales) == ([GenreTag.ROCK], ["en"])
        assert user_track.source == TrackSource.HISTORY | TrackSource.DISCOVERY

    async def test__track_shared__created_once(
        self,
        user: User,
        uow: UnitOfWorkPort,
        playlist_repository: PlaylistRepository,
        entry: PlaylistEntryInput,
    ) -> None:
        other_entry = entry.model_copy(update={"provider_id": "other-playlist-id"})

        result = await import_playlists(user_id=user.id, entries=[entry, other_entry], uow=uow)

        assert (result.imported_count, result.tracks_created_count) == (2, 1)
        playlists = [
            await playlist_repository.get(user_id=user.id, playlist_id=listed.id)
            for listed in await playlist_repository.get_list(user_id=user.id)
        ]
        assert [len(playlist.tracks) for playlist in playlists if playlist is not None] == [1, 1]

    async def test__already_there__skipped(
        self,
        user: User,
        uow: UnitOfWorkPort,
        playlist_repository: PlaylistRepository,
        entry: PlaylistEntryInput,
    ) -> None:
        first = await import_playlists(user_id=user.id, entries=[entry, entry], uow=uow)

        second = await import_playlists(user_id=user.id, entries=[entry], uow=uow)

        assert (first.imported_count, first.skipped_count) == (1, 1)
        assert (second.imported_count, second.skipped_count, second.tracks_created_count) == (0, 1, 0)
        assert await playlist_repository.count(user_id=user.id) == 1

    async def test__profile_unknown__unlinked(
        self,
        user: User,
        uow: UnitOfWorkPort,
        playlist_repository: PlaylistRepository,
        entry: PlaylistEntryInput,
    ) -> None:
        result = await import_playlists(user_id=user.id, entries=[entry], uow=uow)

        assert result.imported_count == 1
        [playlist] = await playlist_repository.get_list(user_id=user.id)
        assert playlist.profile_id is None
