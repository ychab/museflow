from museflow.application.ports.repositories.playlist import PlaylistRepository
from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.cli.commands.playlist.export import playlist_export_logic
from museflow.infrastructure.entrypoints.cli.commands.playlist.import_ import playlist_import_logic

from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory


class TestPlaylistImportLogic:
    async def test__nominal(self, user: User, playlist_repository: PlaylistRepository) -> None:
        source_user_db = await UserModelFactory.create_async()
        user_track_db = await UserTrackModelFactory.create_async(user_id=source_user_db.id)
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=source_user_db.id, user_track_ids=[user_track_db.id]
        )
        # The data as the YAML file holds it: enums and dates as plain values.
        data = [entry.model_dump(mode="json") for entry in await playlist_export_logic(email=source_user_db.email)]

        result = await playlist_import_logic(email=user.email, data=data)

        assert (result.imported_count, result.skipped_count, result.tracks_created_count) == (1, 0, 1)
        [playlist] = await playlist_repository.get_list(user_id=user.id)
        assert playlist.provider_id == playlist_db.provider_id
