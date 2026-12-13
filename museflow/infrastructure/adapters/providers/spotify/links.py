from typing import Final
from urllib.parse import quote

_OPEN_URL: Final[str] = "https://open.spotify.com"


def build_track_url(track_id: str) -> str:
    return f"{_OPEN_URL}/track/{quote(track_id, safe='')}"


def build_playlist_url(playlist_id: str) -> str:
    return f"{_OPEN_URL}/playlist/{quote(playlist_id, safe='')}"
