from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.infrastructure.adapters.database.models import TrackModel

from tests.integration.factories.models.track import TrackModelFactory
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

    async def test__track__shared__fields_refused(self) -> None:
        track_db = await TrackModelFactory.create_async()

        with pytest.raises(ValueError, match="has its own genres, name"):
            await UserTrackModelFactory.create_async(track_id=track_db.id, name="Creep", genres=["rock"])

    async def test__track__shared(self) -> None:
        user_track_db = await UserTrackModelFactory.create_async()

        other_db = await UserTrackModelFactory.create_async(track_id=user_track_db.track_id)

        assert other_db.track_id == user_track_db.track_id
        assert other_db.user_id != user_track_db.user_id
