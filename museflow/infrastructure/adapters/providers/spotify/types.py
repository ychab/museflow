from enum import StrEnum
from typing import Final
from typing import LiteralString

LocalUnsupported: Final[LiteralString] = "local_unsupported"

# Spotify hard limit for POST /playlists/{id}/items
SPOTIFY_PLAYLIST_ITEMS_LIMIT: Final[int] = 100


class SpotifyScope(StrEnum):
    """Spotify OAuth scopes for user-related operations.

    See: https://developer.spotify.com/documentation/web-api/concepts/scopes
    """

    PLAYLIST_MODIFY_PUBLIC = "playlist-modify-public"  # to write the playlists created public
    PLAYLIST_MODIFY_PRIVATE = "playlist-modify-private"  # to write the private ones
    USER_MODIFY_PLAYBACK_STATE = "user-modify-playback-state"  # to start and pause a track on the user's device
    USER_LIBRARY_MODIFY = "user-library-modify"  # to remove a playlist from the user's library

    @classmethod
    def required_scopes(cls) -> str:
        """Returns a space-separated string of required scopes for the application."""
        scopes = [
            cls.PLAYLIST_MODIFY_PUBLIC,
            cls.PLAYLIST_MODIFY_PRIVATE,
            cls.USER_MODIFY_PLAYBACK_STATE,
            cls.USER_LIBRARY_MODIFY,
        ]
        return " ".join(scope.value for scope in scopes)
