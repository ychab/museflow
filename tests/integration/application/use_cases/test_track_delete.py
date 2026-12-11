from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_delete import DeleteTracksUseCase
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.infrastructure.adapters.database.models import UserTrackModel

from tests.integration.factories.models.track import UserTrackModelFactory


class TestDeleteTracksUseCase:
    async def test__find__by_artist_name_and_source(self, uow: UnitOfWorkPort, user: User) -> None:
        creep_db = await UserTrackModelFactory.create_async(
            user_id=user.id,
            artists=["Radiohead"],
            name="Creep",
            source=TrackSource.HISTORY,
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id,
            artists=["Radiohead"],
            name="Creep",
            source=TrackSource.DISCOVERY,
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id,
            artists=["Radiohead"],
            name="Karma Police",
            source=TrackSource.HISTORY,
        )
        use_case = DeleteTracksUseCase(user_id=user.id, provider=None, uow=uow)

        tracks = await use_case.find(artist="Radiohead", name="Creep", source=TrackSource.HISTORY)

        assert [track.id for track in tracks] == [creep_db.id]

    async def test__delete__by_ids(self, uow: UnitOfWorkPort, user: User) -> None:
        creep_db = await UserTrackModelFactory.create_async(user_id=user.id, artists=["Radiohead"], name="Creep")
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Radiohead"], name="Karma Police")
        use_case = DeleteTracksUseCase(user_id=user.id, provider=None, uow=uow)

        deleted = await use_case.delete(user_track_ids=[creep_db.id])

        assert deleted == 1
        remaining = await use_case.find(artist=None, name=None, source=None)
        assert [user_track.track.name for user_track in remaining] == ["Karma Police"]

    async def test__delete__by_provider(
        self,
        uow: UnitOfWorkPort,
        user: User,
        async_session_db: AsyncSession,
    ) -> None:
        spotify_db = await UserTrackModelFactory.create_async(user_id=user.id)
        # No second provider exists yet: a raw link stands for one, which the entity can't load
        other_db = await UserTrackModelFactory.create_async(
            user_id=user.id, provider_links=[{"provider": "other", "provider_id": "other-id"}]
        )
        use_case = DeleteTracksUseCase(user_id=user.id, provider=MusicProvider.SPOTIFY, uow=uow)

        deleted = await use_case.delete(user_track_ids=[spotify_db.id, other_db.id])

        assert deleted == 1
        stmt = select(UserTrackModel.id).where(UserTrackModel.user_id == user.id)
        assert list((await async_session_db.execute(stmt)).scalars()) == [other_db.id]

    async def test__purge__no_provider(self, uow: UnitOfWorkPort, user: User) -> None:
        await UserTrackModelFactory.create_batch_async(size=3, user_id=user.id)
        other_track_db = await UserTrackModelFactory.create_async()
        use_case = DeleteTracksUseCase(user_id=user.id, provider=None, uow=uow)

        deleted = await use_case.purge()

        assert deleted == 3
        async with uow:
            assert await uow.tracks.get_list(user_id=other_track_db.user_id) != []

    async def test__purge__by_provider(
        self,
        uow: UnitOfWorkPort,
        user: User,
        async_session_db: AsyncSession,
    ) -> None:
        await UserTrackModelFactory.create_batch_async(size=2, user_id=user.id)
        # No second provider exists yet: a raw link stands for one, which the entity can't load
        other_db = await UserTrackModelFactory.create_async(
            user_id=user.id, provider_links=[{"provider": "other", "provider_id": "other-id"}]
        )
        use_case = DeleteTracksUseCase(user_id=user.id, provider=MusicProvider.SPOTIFY, uow=uow)

        deleted = await use_case.purge()

        assert deleted == 2
        stmt = select(UserTrackModel.id).where(UserTrackModel.user_id == user.id)
        assert list((await async_session_db.execute(stmt)).scalars()) == [other_db.id]
