import uuid

from museflow.domain.const import ALBUM_COVER_SMALL_MIN_WIDTH
from museflow.domain.const import TRACK_ARTISTS_MAX
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import Track
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.value_objects.auth import OAuthProviderTokenPayload
from museflow.domain.value_objects.track import AlbumCover
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyAlbum
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyPlaylist
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyToken
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyTrack
from museflow.infrastructure.utils.text import is_track_name_too_long


def to_domain_token_payload(
    spotify_token: SpotifyToken,
    existing_refresh_token: str | None = None,
) -> OAuthProviderTokenPayload:
    """Keeps `existing_refresh_token` when Spotify sends no refresh token, as on a refresh."""
    refresh_token = spotify_token.refresh_token or existing_refresh_token
    if not refresh_token:
        raise ValueError("Refresh token is missing from both response and existing state.")

    return OAuthProviderTokenPayload(
        token_type=spotify_token.token_type,
        access_token=spotify_token.access_token,
        refresh_token=refresh_token,
        expires_at=spotify_token.expires_at,  # type: ignore[arg-type]
    )


def to_domain_track(spotify_track: SpotifyTrack) -> Track:
    """Leaves out a featuring or an album whose name is too long, rather than the track: neither keys it."""
    names = [artist.name for artist in spotify_track.artists]
    artists = names[:1] + [name for name in names[1:] if not is_track_name_too_long(name)]
    album_name = spotify_track.album.name if spotify_track.album else None

    return Track(
        name=spotify_track.name,
        provider_links=[ProviderLink(provider=MusicProvider.SPOTIFY, provider_id=spotify_track.id)],
        artists=artists[:TRACK_ARTISTS_MAX],
        # An accepted risk: the album also spots a live recording, missed for a name no real album has
        album_name=None if is_track_name_too_long(album_name) else album_name,
        album_year=_to_year(spotify_track.album.release_date) if spotify_track.album else None,
    )


def to_domain_album_cover(spotify_album: SpotifyAlbum | None) -> AlbumCover | None:
    """Picks the sizes by width, which Spotify doesn't document: an image of unknown width counts as the smallest."""
    if spotify_album is None or not spotify_album.images:
        return None

    images = sorted(spotify_album.images, key=lambda image: image.width or 0)
    small = next((image for image in images if (image.width or 0) >= ALBUM_COVER_SMALL_MIN_WIDTH), images[-1])

    return AlbumCover(small=small.url, large=images[-1].url)


def to_domain_playlist(
    spotify_playlist: SpotifyPlaylist,
    title: str,
    user_id: uuid.UUID,
    type: PlaylistType,
) -> Playlist:
    return Playlist(
        user_id=user_id,
        title=title,
        provider=MusicProvider.SPOTIFY,
        provider_id=spotify_playlist.id,
        snapshot_id=spotify_playlist.snapshot_id,
        type=type,
    )


def _to_year(release_date: str | None) -> int | None:
    # Spotify fills an unknown date with "0000".
    year = release_date[:4] if release_date else ""
    return int(year) if year.isdigit() and int(year) > 0 else None
