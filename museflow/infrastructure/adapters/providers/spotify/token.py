import asyncio
from datetime import UTC
from datetime import datetime
from datetime import timedelta

from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyToken


class SpotifyAppToken:
    """The application's token, shared by the adapters of one process: one request an hour, not per call."""

    def __init__(self, buffer_seconds: int) -> None:
        self._buffer = timedelta(seconds=buffer_seconds)
        self._token: SpotifyToken | None = None
        # Kept apart: the token's own `expires_at` counts from the moment it is read
        self._expires_at = datetime.min.replace(tzinfo=UTC)
        self._lock = asyncio.Lock()

    async def get(self, oauth_client: SpotifyOAuthAdapter) -> SpotifyToken:
        async with self._lock:
            if self._token is None or self._expires_at - self._buffer <= datetime.now(UTC):
                self._token = await oauth_client.request_app_token()
                self._expires_at = datetime.now(UTC) + timedelta(seconds=self._token.expires_in)

            return self._token

    def discard(self, token: SpotifyToken) -> None:
        """Drops a token Spotify refused, unless another call already replaced it."""
        if self._token is token:
            self._token = None
