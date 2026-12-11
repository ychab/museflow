from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.cli.commands.playlist.view import playlist_view_logic

from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory


class TestPlaylistViewLogic:
    async def test__nominal(self, user: User) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, user_track_ids=[user_track_db.id])

        await playlist_view_logic(email=user.email, playlist_id=playlist_db.id)
