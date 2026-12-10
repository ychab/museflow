from sqlalchemy.ext.asyncio import AsyncSession

from museflow.infrastructure.adapters.database.models import TrackModel

from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory


class TestUserTrackModelFactory:
    async def test__user__default(self) -> None:
        user_track_db = await UserTrackModelFactory.create_async()
        assert user_track_db.user_id is not None

    async def test__user__provided(self) -> None:
        user_db = await UserModelFactory.create_async()
        user_track_db = await UserTrackModelFactory.create_async(user_id=user_db.id)
        assert user_track_db.user_id == user_db.id

    async def test__track__fields_given(self, async_session_db: AsyncSession) -> None:
        user_track_db = await UserTrackModelFactory.create_async(name="Creep")

        track_db = await async_session_db.get_one(TrackModel, user_track_db.track_id)
        assert track_db.name == "Creep"

    async def test__track__shared(self) -> None:
        user_track_db = await UserTrackModelFactory.create_async()

        other_db = await UserTrackModelFactory.create_async(track_id=user_track_db.track_id)

        assert other_db.track_id == user_track_db.track_id
        assert other_db.user_id != user_track_db.user_id
