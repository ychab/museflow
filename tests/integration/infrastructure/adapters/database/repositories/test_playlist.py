import uuid

from sqlalchemy import delete
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.ports.repositories.playlist import PlaylistRepository
from museflow.application.ports.repositories.track import TrackRepository
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistTrackModel
from museflow.infrastructure.adapters.database.models.track import UserTrackModel

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.unit.factories.entities.playlist import PlaylistFactory


class TestPlaylistSQLRepository:
    async def test__create__creates_playlist_and_tracks(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
        playlist_repository: PlaylistRepository,
    ) -> None:
        taste_profile_db = await TasteProfileModelFactory.create_async(user_id=user.id)

        # Create a real Track in museflow_track first (FK constraint)
        track = await UserTrackModelFactory.create_entity_async(user_id=user.id)

        playlist_id = uuid.uuid4()
        playlist = PlaylistFactory.build(
            id=playlist_id,
            user_id=user.id,
            profile_id=taste_profile_db.id,
            tracks=[track],
        )

        saved = await playlist_repository.create(playlist)

        assert saved.id == playlist.id
        assert saved.user_id == user.id
        assert saved.title == playlist.title

        playlist_count = (
            await async_session_db.execute(
                select(func.count()).select_from(PlaylistModel).where(PlaylistModel.id == playlist.id)
            )
        ).scalar()
        assert playlist_count == 1

        track_count = (
            await async_session_db.execute(
                select(func.count())
                .select_from(PlaylistTrackModel)
                .where(PlaylistTrackModel.playlist_id == playlist.id)
            )
        ).scalar()
        assert track_count == 1

    async def test__create__includes_tracks_in_result(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        taste_profile_db = await TasteProfileModelFactory.create_async(user_id=user.id)

        track_1 = await UserTrackModelFactory.create_entity_async(user_id=user.id)
        track_2 = await UserTrackModelFactory.create_entity_async(user_id=user.id)

        playlist_id = uuid.uuid4()
        playlist = PlaylistFactory.build(
            id=playlist_id,
            user_id=user.id,
            profile_id=taste_profile_db.id,
            provider=MusicProvider.SPOTIFY,
            tracks=[track_1, track_2],
        )

        saved = await playlist_repository.create(playlist)

        assert len(saved.tracks) == 2
        assert saved.cover_provider_id == track_1.track.provider_links[0].provider_id

    async def test__get_list__returns_playlists_ordered_desc(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlist_older = await PlaylistModelFactory.create_async(user_id=user.id)
        playlist_newer = await PlaylistModelFactory.create_async(user_id=user.id)

        playlists = await playlist_repository.get_list(user.id)

        assert len(playlists) >= 2
        ids = [p.id for p in playlists]
        assert playlist_newer.id in ids
        assert playlist_older.id in ids
        # Newer should appear before older
        assert ids.index(playlist_newer.id) < ids.index(playlist_older.id)

    async def test__get_list__profile_name(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="winter")
        discovery_db = await PlaylistModelFactory.create_async(
            user_id=user.id,
            type=PlaylistType.DISCOVERY,
            profile_id=profile_db.id,
        )
        history_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.HISTORY)

        playlists = await playlist_repository.get_list(user.id)

        profile_names = {playlist.id: playlist.profile_name for playlist in playlists}
        assert profile_names == {discovery_db.id: "winter", history_db.id: None}

    async def test__get_list__type(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        explore_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.EXPLORE)
        await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.HISTORY)

        playlists = await playlist_repository.get_list(user.id, type=PlaylistType.EXPLORE)

        assert [playlist.id for playlist in playlists] == [explore_db.id]

    async def test__get_list__returns_empty_for_unknown_user(
        self,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlists = await playlist_repository.get_list(uuid.uuid4())
        assert playlists == []

    async def test__get_list__tracks_not_included(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        # Playlist has a track in the DB, but list() should not hydrate tracks
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, user_track_ids=[user_track_db.id])

        playlists = await playlist_repository.get_list(user.id)

        matching = [p for p in playlists if p.id == playlist_db.id]
        assert len(matching) == 1
        assert matching[0].tracks == []

    async def test__get_list__page(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlists_db = [await PlaylistModelFactory.create_async(user_id=user.id) for _ in range(3)]

        playlists = await playlist_repository.get_list(user.id, limit=2, offset=1)

        assert [playlist.id for playlist in playlists] == [playlists_db[1].id, playlists_db[0].id]

    async def test__get_list__same_created_at__ordered_by_id(
        self,
        user: User,
        async_session_db: AsyncSession,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlists_db = [await PlaylistModelFactory.create_async(user_id=user.id) for _ in range(3)]
        await async_session_db.execute(update(PlaylistModel).values(created_at=func.now()))

        playlists = await playlist_repository.get_list(user.id)

        assert [playlist.id for playlist in playlists] == sorted(playlist_db.id for playlist_db in playlists_db)

    async def test__get_list__cover_provider_id__first_by_position(
        self,
        user: User,
        async_session_db: AsyncSession,
        playlist_repository: PlaylistRepository,
    ) -> None:
        inserted_first = await UserTrackModelFactory.create_entity_async(user_id=user.id)
        inserted_last = await UserTrackModelFactory.create_entity_async(user_id=user.id)
        await PlaylistModelFactory.create_async(
            user_id=user.id, provider=MusicProvider.SPOTIFY, user_track_ids=[inserted_first.id, inserted_last.id]
        )
        await async_session_db.execute(
            update(PlaylistTrackModel).where(PlaylistTrackModel.user_track_id == inserted_first.id).values(position=2)
        )

        playlists = await playlist_repository.get_list(user.id)

        assert [playlist.cover_provider_id for playlist in playlists] == [
            inserted_last.track.provider_links[0].provider_id
        ]

    async def test__get_list__cover_provider_id__empty_playlist(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        await PlaylistModelFactory.create_async(user_id=user.id, user_track_ids=[])

        playlists = await playlist_repository.get_list(user.id)

        assert [playlist.cover_provider_id for playlist in playlists] == [None]

    async def test__get_list__cover_provider_id__no_link_at_provider(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(
            user_id=user.id, provider_links=[{"provider": "other", "provider_id": "abc"}]
        )
        await PlaylistModelFactory.create_async(user_id=user.id, user_track_ids=[user_track_db.id])

        playlists = await playlist_repository.get_list(user.id)

        assert [playlist.cover_provider_id for playlist in playlists] == [None]

    async def test__cover_provider_id__first_track_deleted(
        self,
        user: User,
        async_session_db: AsyncSession,
        playlist_repository: PlaylistRepository,
    ) -> None:
        first = await UserTrackModelFactory.create_entity_async(user_id=user.id)
        second = await UserTrackModelFactory.create_entity_async(user_id=user.id)
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=user.id, provider=MusicProvider.SPOTIFY, user_track_ids=[first.id, second.id]
        )
        await async_session_db.execute(delete(UserTrackModel).where(UserTrackModel.id == first.id))

        playlists = await playlist_repository.get_list(user.id)
        playlist = await playlist_repository.get(user.id, playlist_db.id)

        second_provider_id = second.track.provider_links[0].provider_id
        assert [listed.cover_provider_id for listed in playlists] == [second_provider_id]
        assert playlist is not None
        assert playlist.cover_provider_id == second_provider_id

    async def test__count(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.EXPLORE)
        await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.HISTORY)
        other_user_db = await UserModelFactory.create_async()
        await PlaylistModelFactory.create_async(user_id=other_user_db.id, type=PlaylistType.EXPLORE)

        assert await playlist_repository.count(user.id) == 2
        assert await playlist_repository.count(user.id, type=PlaylistType.EXPLORE) == 1
        assert await playlist_repository.count(user.id, provider=MusicProvider.SPOTIFY) == 2

    async def test__get__returns_playlist_with_tracks(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, user_track_ids=[user_track_db.id])

        result = await playlist_repository.get(user.id, playlist_db.id)

        assert result is not None
        assert result.id == playlist_db.id
        assert len(result.tracks) == 1
        assert result.tracks[0].id == user_track_db.id

    async def test__get__returns_playlist_without_tracks(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, user_track_ids=[])

        result = await playlist_repository.get(user.id, playlist_db.id)

        assert result is not None
        assert result.id == playlist_db.id
        assert result.tracks == []
        assert result.cover_provider_id is None

    async def test__get__returns_none_when_not_found(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        result = await playlist_repository.get(user.id, uuid.uuid4())
        assert result is None

    async def test__get__returns_none_for_wrong_user(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        result = await playlist_repository.get(uuid.uuid4(), playlist_db.id)
        assert result is None

    async def test__get_by_job_id__found(self, user: User, playlist_repository: PlaylistRepository) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id)
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=user.id, job_id=job_db.id, user_track_ids=[user_track_db.id]
        )
        await PlaylistModelFactory.create_async(user_id=user.id)  # Made by hand

        result = await playlist_repository.get_by_job_id(user.id, job_db.id)

        assert result is not None
        assert (result.id, result.job_id) == (playlist_db.id, job_db.id)
        assert [track.id for track in result.tracks] == [user_track_db.id]

    async def test__get_by_job_id__not_found(self, user: User, playlist_repository: PlaylistRepository) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id)
        await PlaylistModelFactory.create_async(job_id=job_db.id)  # Another user

        assert await playlist_repository.get_by_job_id(user.id, job_db.id) is None

    async def test__get_user_track_ids__filters_by_type_and_user(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        history_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        discovery_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        other_user_track_db = await UserTrackModelFactory.create_async()

        await PlaylistModelFactory.create_async(
            user_id=user.id, type=PlaylistType.HISTORY, user_track_ids=[history_track_db.id]
        )
        await PlaylistModelFactory.create_async(
            user_id=user.id, type=PlaylistType.DISCOVERY, user_track_ids=[discovery_track_db.id]
        )
        await PlaylistModelFactory.create_async(
            user_id=other_user_track_db.user_id, type=PlaylistType.HISTORY, user_track_ids=[other_user_track_db.id]
        )

        user_track_ids = await playlist_repository.get_user_track_ids(user.id, type=PlaylistType.HISTORY)

        assert user_track_ids == frozenset({history_track_db.id})

    async def test__get_user_track_ids__distinct_across_playlists(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)

        await PlaylistModelFactory.create_async(
            user_id=user.id, type=PlaylistType.HISTORY, user_track_ids=[user_track_db.id]
        )
        await PlaylistModelFactory.create_async(
            user_id=user.id, type=PlaylistType.HISTORY, user_track_ids=[user_track_db.id]
        )

        user_track_ids = await playlist_repository.get_user_track_ids(user.id, type=PlaylistType.HISTORY)

        assert user_track_ids == frozenset({user_track_db.id})

    async def test__get_user_track_ids__empty_when_no_match(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        user_track_ids = await playlist_repository.get_user_track_ids(user.id, type=PlaylistType.HISTORY)
        assert user_track_ids == frozenset()

    async def test__delete__deletes_playlist_and_returns_true(
        self,
        async_session_db: AsyncSession,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        deleted = await playlist_repository.delete(user.id, playlist_db.id)
        assert deleted is True

        playlist_count = (
            await async_session_db.execute(
                select(func.count()).select_from(PlaylistModel).where(PlaylistModel.id == playlist_db.id)
            )
        ).scalar()
        assert playlist_count == 0

        track_count = (
            await async_session_db.execute(
                select(func.count())
                .select_from(PlaylistTrackModel)
                .where(PlaylistTrackModel.playlist_id == playlist_db.id)
            )
        ).scalar()
        assert track_count == 0

    async def test__delete__returns_false_when_not_found(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        deleted = await playlist_repository.delete(user.id, uuid.uuid4())
        assert deleted is False

    async def test__delete__returns_false_for_wrong_user(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        deleted = await playlist_repository.delete(uuid.uuid4(), playlist_db.id)

        assert deleted is False

    async def test__purge__deletes_all_for_user(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        await PlaylistModelFactory.create_async(user_id=user.id)
        await PlaylistModelFactory.create_async(user_id=user.id)

        count = await playlist_repository.purge(user.id)

        assert count == 2
        assert await playlist_repository.get_list(user.id) == []

    async def test__purge__filters_by_type(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.DISCOVERY)

        count = await playlist_repository.purge(user.id, type=PlaylistType.DISCOVERY)

        assert count == 1

    async def test__purge__filters_by_provider(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        await PlaylistModelFactory.create_async(user_id=user.id, provider=MusicProvider.SPOTIFY)

        count = await playlist_repository.purge(user.id, provider=MusicProvider.SPOTIFY)

        assert count == 1

    async def test__purge__returns_zero_when_no_match(
        self,
        playlist_repository: PlaylistRepository,
    ) -> None:
        count = await playlist_repository.purge(uuid.uuid4())
        assert count == 0

    async def test__purge__does_not_affect_other_users(
        self,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async()
        await PlaylistModelFactory.create_async(user_id=user.id)

        count = await playlist_repository.purge(user.id)

        assert count == 1
        result = await playlist_repository.get(playlist_db.user_id, playlist_db.id)
        assert result is not None
