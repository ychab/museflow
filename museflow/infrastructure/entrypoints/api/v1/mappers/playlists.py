from museflow.domain.entities.playlist import Playlist
from museflow.infrastructure.adapters.providers.links import build_playlist_url
from museflow.infrastructure.entrypoints.api.v1.mappers.tracks import to_track_provider_link_responses
from museflow.infrastructure.entrypoints.api.v1.schemas.playlists import PlaylistResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.playlists import PlaylistSummaryResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.playlists import PlaylistTrackResponse


def to_playlist_summary_response(playlist: Playlist) -> PlaylistSummaryResponse:
    return PlaylistSummaryResponse(
        id=playlist.id,
        title=playlist.title,
        type=playlist.type,
        provider=playlist.provider,
        provider_id=playlist.provider_id,
        url=build_playlist_url(playlist.provider, playlist.provider_id),
        cover_provider_id=playlist.cover_provider_id,
        dominant_genre=playlist.dominant_genre,
        prompt=playlist.prompt,
        focus=playlist.focus,
        verdict=playlist.verdict,
        verdict_reason=playlist.verdict_reason,
        created_at=playlist.created_at,
    )


def to_playlist_response(playlist: Playlist) -> PlaylistResponse:
    return PlaylistResponse(
        **to_playlist_summary_response(playlist).model_dump(),
        reasoning=playlist.reasoning,
        profile_id=playlist.profile_id,
        profile_name=playlist.profile_name,
        tracks=[
            PlaylistTrackResponse(
                id=user_track.id,
                name=user_track.track.name,
                artists=user_track.track.artists,
                album_name=user_track.track.album_name,
                score=user_track.score,
                provider_links=to_track_provider_link_responses(user_track.track),
            )
            for user_track in playlist.tracks
        ],
    )
