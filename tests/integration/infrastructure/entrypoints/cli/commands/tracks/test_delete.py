from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.cli.commands.tracks.delete import tracks_delete_logic

from tests.integration.factories.models.track import TrackModelFactory


class TestTracksDeleteLogic:
    async def test__nominal__by_artist(self, user: User) -> None:
        await TrackModelFactory.create_async(user_id=user.id, artists=["Radiohead"])
        await TrackModelFactory.create_async(user_id=user.id, artists=["Portishead"])

        result = await tracks_delete_logic(
            email=user.email, artist="Radiohead", name=None, source=None, provider=None, yes=True
        )
        assert result.deleted_count == 1

        remaining = await tracks_delete_logic(
            email=user.email, artist="Portishead", name=None, source=None, provider=None, yes=True
        )
        assert remaining.deleted_count == 1

    async def test__nominal__by_id(self, user: User) -> None:
        creep_db = await TrackModelFactory.create_async(user_id=user.id, name="Creep")
        karma_db = await TrackModelFactory.create_async(user_id=user.id, name="Karma Police")

        result = await tracks_delete_logic(
            email=user.email, artist=None, name=None, source=None, provider=None, track_id=creep_db.id, yes=True
        )
        assert result.deleted_count == 1

        remaining = await tracks_delete_logic(
            email=user.email, artist=None, name=None, source=None, provider=None, track_id=karma_db.id, yes=True
        )
        assert remaining.deleted_count == 1
