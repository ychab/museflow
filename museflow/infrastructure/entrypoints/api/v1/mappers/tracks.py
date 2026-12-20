import base64
from typing import Final

from pydantic import TypeAdapter

from museflow.application.outputs.pagination import TrackPageKey
from museflow.domain.entities.track import Track
from museflow.domain.entities.track import UserTrack
from museflow.domain.utils.text import has_unstorable_chars
from museflow.domain.value_objects.track import AlbumCover
from museflow.infrastructure.adapters.providers.links import build_track_url
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import AlbumCoverResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackProviderLinkResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackResponse

TrackPageKeyAdapter: Final[TypeAdapter[TrackPageKey]] = TypeAdapter(TrackPageKey)


def to_cursor(key: TrackPageKey) -> str:
    """The key of a page, opaque to the client: it only sends it back. URL-safe and unpadded, as it travels in a query.

    Unsigned: the key holds the user's own values, and a forged one only moves where their own search starts.
    """
    return base64.urlsafe_b64encode(TrackPageKeyAdapter.dump_json(key)).decode().rstrip("=")


def to_track_page_key(cursor: str) -> TrackPageKey:
    """Raises:
    ValueError: If the cursor is not one this API gave (not base64, not JSON, or not a key).
    """
    key = TrackPageKeyAdapter.validate_json(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    if has_unstorable_chars(key.name):
        raise ValueError("No track has such a name")

    return key


def to_track_response(user_track: UserTrack) -> TrackResponse:
    track = user_track.track
    return TrackResponse(
        id=user_track.id,
        name=track.name,
        artists=track.artists,
        album_name=track.album_name,
        played_count=user_track.played_count,
        score=user_track.score,
        genres=track.genres,
        moods=track.moods,
        locales=track.locales,
        provider_links=to_track_provider_link_responses(track),
    )


def to_track_provider_link_responses(track: Track) -> list[TrackProviderLinkResponse]:
    return [
        TrackProviderLinkResponse(
            provider=link.provider,
            provider_id=link.provider_id,
            url=build_track_url(link.provider, link.provider_id),
        )
        for link in track.provider_links
    ]


def to_album_cover_response(cover: AlbumCover | None) -> AlbumCoverResponse | None:
    return AlbumCoverResponse(small=cover.small, large=cover.large) if cover else None
