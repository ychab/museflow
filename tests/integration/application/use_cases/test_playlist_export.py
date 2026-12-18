from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.playlist_export import export_playlists
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import TrackSource

from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory


class TestExportPlaylistsUseCase:
    async def test__nominal(self, user: User, uow: UnitOfWorkPort) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="my-profile")
        track_db = await TrackModelFactory.create_async(
            # Two releases of one song, merged into one track
            provider_links=[
                {"provider": "spotify", "provider_id": "single-id"},
                {"provider": "spotify", "provider_id": "album-id"},
            ],
        )
        user_track_db = await UserTrackModelFactory.create_async(
            user_id=user.id,
            track_id=track_db.id,
            source=TrackSource.HISTORY | TrackSource.DISCOVERY,
        )
        discovery_db = await PlaylistModelFactory.create_async(
            user_id=user.id, type=PlaylistType.DISCOVERY, profile_id=profile_db.id, user_track_ids=[user_track_db.id]
        )
        history_db = await PlaylistModelFactory.create_async(
            user_id=user.id, type=PlaylistType.HISTORY, dominant_genre=None, user_track_ids=[]
        )
        await PlaylistModelFactory.create_async()

        entries = {entry.provider_id: entry for entry in await export_playlists(user_id=user.id, uow=uow)}

        assert entries.keys() == {discovery_db.provider_id, history_db.provider_id}
        assert entries[history_db.provider_id].profile_name is None
        assert entries[history_db.provider_id].dominant_genre is None
        assert entries[history_db.provider_id].tracks == []
        discovery = entries[discovery_db.provider_id]
        assert discovery.profile_name == "my-profile"
        assert discovery.prompt == discovery_db.prompt
        assert discovery.dominant_genre == discovery_db.dominant_genre
        assert discovery.created_at == discovery_db.created_at
        [track] = discovery.tracks
        assert (track.fingerprint, track.name, track.artists) == (
            track_db.fingerprint,
            track_db.name,
            track_db.artists,
        )
        assert track.source == TrackSource.HISTORY | TrackSource.DISCOVERY
        assert [(link.provider, link.provider_id) for link in track.provider_links] == [
            (MusicProvider.SPOTIFY, "single-id"),
            (MusicProvider.SPOTIFY, "album-id"),
        ]
