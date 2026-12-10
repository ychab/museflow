from museflow.domain.entities.playlist import Playlist
from museflow.infrastructure.entrypoints.api.v1.schemas.playlists import PlaylistResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.playlists import PlaylistTrackResponse


def to_playlist_response(playlist: Playlist) -> PlaylistResponse:
    return PlaylistResponse(
        id=playlist.id,
        name=playlist.name,
        type=playlist.type,
        provider=playlist.provider,
        provider_id=playlist.provider_id,
        prompt=playlist.prompt,
        focus=playlist.focus,
        created_at=playlist.created_at,
        reasoning=playlist.reasoning,
        profile_id=playlist.profile_id,
        tracks=[
            PlaylistTrackResponse(
                id=user_track.id,
                name=user_track.track.name,
                artists=user_track.track.artists,
                album_name=user_track.track.album_name,
                score=user_track.score,
            )
            for user_track in playlist.tracks
        ],
    )
