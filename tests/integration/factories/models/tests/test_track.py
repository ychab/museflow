import uuid

import pytest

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

    async def test__get_or_create__get(self) -> None:
        user_track_existing_db = await UserTrackModelFactory.create_async()

        user_track_db, created = await UserTrackModelFactory.get_or_create(
            user_id=user_track_existing_db.user_id,
            fingerprint=user_track_existing_db.fingerprint,
        )
        assert user_track_db.id == user_track_existing_db.id
        assert user_track_db.fingerprint == user_track_existing_db.fingerprint
        assert created is False

    async def test__get_or_create__create(self) -> None:
        user_db = await UserModelFactory.create_async()
        fingerprint = str(uuid.uuid4())

        user_track_db, created = await UserTrackModelFactory.get_or_create(
            user_id=user_db.id,
            fingerprint=fingerprint,
        )
        assert user_track_db.id is not None
        assert user_track_db.fingerprint == fingerprint
        assert created is True

    @pytest.mark.parametrize(
        ("user_id", "fingerprint"),
        [
            ("", ""),
            ("foo-bar-baz", ""),
            ("", "foo-bar-baz"),
        ],
    )
    async def test__get_or_create__exception(self, user_id: uuid.UUID, fingerprint: str) -> None:
        with pytest.raises(ValueError, match="You must provide 'user_id' and 'fingerprint' for uniqueness."):
            await UserTrackModelFactory.get_or_create(user_id=user_id, fingerprint=fingerprint)
