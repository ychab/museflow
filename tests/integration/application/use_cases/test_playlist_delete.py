from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.repositories.playlist import PlaylistRepository
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.playlist_delete import DeletePlaylistUseCase
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import Verdict
from museflow.infrastructure.adapters.database.models.playlist import PlaylistVerdictModel

from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.playlist import PlaylistVerdictModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory


class TestDeletePlaylistUseCase:
    async def test__single_delete__nominal(
        self,
        uow: UnitOfWorkPort,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        await DeletePlaylistUseCase(user_id=user.id, uow=uow).delete(playlist_id=playlist_db.id)
        assert await playlist_repository.get(user.id, playlist_db.id) is None

    async def test__find_matching__filtered(
        self,
        uow: UnitOfWorkPort,
        user: User,
    ) -> None:
        explore_db = await PlaylistModelFactory.create_async(
            user_id=user.id,
            type=PlaylistType.EXPLORE,
            provider=MusicProvider.SPOTIFY,
        )
        await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.DISCOVERY)
        await PlaylistModelFactory.create_async(type=PlaylistType.EXPLORE)

        playlists = await DeletePlaylistUseCase(user_id=user.id, uow=uow).find_matching(
            type=PlaylistType.EXPLORE,
            provider=MusicProvider.SPOTIFY,
        )

        assert [playlist.id for playlist in playlists] == [explore_db.id]

    async def test__purge__nominal(
        self,
        uow: UnitOfWorkPort,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        await PlaylistModelFactory.create_async(user_id=user.id)
        await PlaylistModelFactory.create_async(user_id=user.id)

        count = await DeletePlaylistUseCase(user_id=user.id, uow=uow).purge(type=None, provider=None)

        assert count == 2
        assert await playlist_repository.get_list(user.id) == []

    @pytest.mark.wiremock("spotify")
    async def test__single_delete__include_remote__nominal(
        self,
        uow: UnitOfWorkPort,
        user: User,
        playlist_repository: PlaylistRepository,
        spotify_library: ProviderLibraryPort,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        use_case = DeletePlaylistUseCase(user_id=user.id, uow=uow)
        playlist = await use_case.find(playlist_id=playlist_db.id)
        await use_case.delete_remote(
            playlist=playlist,
            provider_libraries={MusicProvider.SPOTIFY: spotify_library},
        )

        assert await playlist_repository.get(user.id, playlist_db.id) is None

    @pytest.mark.wiremock("spotify")
    async def test__single_delete__include_remote__without_tracks(
        self,
        uow: UnitOfWorkPort,
        user: User,
        playlist_repository: PlaylistRepository,
        spotify_library: ProviderLibraryPort,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, user_track_ids=[])

        use_case = DeletePlaylistUseCase(user_id=user.id, uow=uow)
        playlist = await use_case.find(playlist_id=playlist_db.id)
        await use_case.delete_remote(
            playlist=playlist,
            provider_libraries={MusicProvider.SPOTIFY: spotify_library},
        )

        assert await playlist_repository.get(user.id, playlist_db.id) is None

    async def test__purge__filtered(
        self,
        uow: UnitOfWorkPort,
        user: User,
        playlist_repository: PlaylistRepository,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=user.id,
            type=PlaylistType.DISCOVERY,
            provider=MusicProvider.SPOTIFY,
        )
        other_type_db = await PlaylistModelFactory.create_async(
            user_id=user.id,
            type=PlaylistType.HISTORY,
            provider=MusicProvider.SPOTIFY,
        )
        explore_db = await PlaylistModelFactory.create_async(
            user_id=user.id,
            type=PlaylistType.EXPLORE,
            provider=MusicProvider.SPOTIFY,
        )

        count = await DeletePlaylistUseCase(user_id=user.id, uow=uow).purge(
            type=PlaylistType.DISCOVERY,
            provider=MusicProvider.SPOTIFY,
        )

        assert count == 1
        assert await playlist_repository.get(user.id, playlist_db.id) is None
        assert await playlist_repository.get(user.id, other_type_db.id) is not None
        assert await playlist_repository.get(user.id, explore_db.id) is not None

    async def test__single_delete__verdict_kept(
        self,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        user: User,
    ) -> None:
        tracks_db = [await UserTrackModelFactory.create_async(user_id=user.id, score=score) for score in (8, 3, None)]
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=user.id,
            type=PlaylistType.DISCOVERY,
            user_track_ids=[track_db.id for track_db in tracks_db],
        )
        await PlaylistVerdictModelFactory.create_async(
            user_id=user.id, playlist_id=playlist_db.id, type=playlist_db.type, verdict=Verdict.DOWN
        )

        await DeletePlaylistUseCase(user_id=user.id, uow=uow).delete(playlist_id=playlist_db.id)

        stmt = select(PlaylistVerdictModel).execution_options(populate_existing=True)
        verdict_db = (await async_session_db.execute(stmt)).scalar_one()
        assert (verdict_db.playlist_id, verdict_db.verdict) == (None, Verdict.DOWN)
        assert (verdict_db.tracks_count, verdict_db.rated_count, verdict_db.rated_sum) == (3, 2, 11)

    async def test__purge__verdicts_kept(
        self,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        user: User,
    ) -> None:
        track_db = await UserTrackModelFactory.create_async(user_id=user.id, score=6)
        purged_db = await PlaylistModelFactory.create_async(
            user_id=user.id, type=PlaylistType.EXPLORE, user_track_ids=[track_db.id]
        )
        kept_db = await PlaylistModelFactory.create_async(
            user_id=user.id, type=PlaylistType.DISCOVERY, user_track_ids=[track_db.id]
        )
        for playlist_db in (purged_db, kept_db):
            await PlaylistVerdictModelFactory.create_async(
                user_id=user.id, playlist_id=playlist_db.id, type=playlist_db.type
            )

        await DeletePlaylistUseCase(user_id=user.id, uow=uow).purge(type=PlaylistType.EXPLORE, provider=None)

        stmt = select(PlaylistVerdictModel).execution_options(populate_existing=True)
        verdicts_db = {verdict_db.type: verdict_db for verdict_db in await async_session_db.scalars(stmt)}
        assert verdicts_db[PlaylistType.EXPLORE].playlist_id is None
        assert verdicts_db[PlaylistType.EXPLORE].rated_sum == 6
        # Its tracks are still there to count
        assert verdicts_db[PlaylistType.DISCOVERY].playlist_id == kept_db.id
        assert verdicts_db[PlaylistType.DISCOVERY].rated_sum is None
