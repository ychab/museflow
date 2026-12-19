from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.cli.commands.playlist.export import playlist_export_logic

from tests.integration.factories.models.playlist import PlaylistModelFactory


class TestPlaylistExportLogic:
    async def test__nominal(self, user: User) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        entries = await playlist_export_logic(email=user.email)

        assert [(entry.provider_id, entry.title) for entry in entries] == [
            (playlist_db.provider_id, playlist_db.title)
        ]
