from typing import Final

_OPEN_URL: Final[str] = "https://open.spotify.com"


def build_track_url(track_id: str) -> str:
    return f"{_OPEN_URL}/track/{track_id}"


def build_playlist_url(playlist_id: str) -> str:
    return f"{_OPEN_URL}/playlist/{playlist_id}"
