from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.domain.entities.user import User
from museflow.infrastructure.adapters.database.models.track import UserTrackModel
from museflow.infrastructure.entrypoints.cli.commands.tracks.delete import tracks_delete_logic

from tests.integration.factories.models.track import UserTrackModelFactory


class TestTracksDeleteLogic:
    async def test__nominal__by_artist(self, user: User) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Radiohead"])
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Portishead"])

        result = await tracks_delete_logic(
            email=user.email, artist="Radiohead", name=None, source=None, provider=None, yes=True
        )
        assert result.deleted_count == 1

        remaining = await tracks_delete_logic(
            email=user.email, artist="Portishead", name=None, source=None, provider=None, yes=True
        )
        assert remaining.deleted_count == 1

    async def test__nominal__by_id(self, async_session_db: AsyncSession, user: User) -> None:
        creep_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Creep")
        karma_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Karma Police")

        result = await tracks_delete_logic(
            email=user.email, artist=None, name=None, source=None, provider=None, track_id=creep_db.id, yes=True
        )

        assert result.deleted_count == 1
        remaining_ids = (
            await async_session_db.scalars(select(UserTrackModel.id).where(UserTrackModel.user_id == user.id))
        ).all()
        assert remaining_ids == [karma_db.id]
