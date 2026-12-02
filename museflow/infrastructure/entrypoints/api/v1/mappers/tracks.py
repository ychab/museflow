import base64
from typing import Final

from pydantic import TypeAdapter

from museflow.application.outputs.pagination import TrackPageKey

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
    return TrackPageKeyAdapter.validate_json(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
