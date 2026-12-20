import asyncio
import itertools
import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any
from typing import Final

import httpx

from museflow.application.ports.providers.catalog import ProviderCatalogPort
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.value_objects.track import AlbumCover
from museflow.infrastructure.adapters.http import RateLimitRetry
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyTokenExpiredError
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_album_cover
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyCatalogTracks
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyToken

logger = logging.getLogger(__name__)


class SpotifyAppToken:
    """The application's token, shared by the catalogue adapters of one process: one request an hour, not per call."""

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


class SpotifyCatalogAdapter(ProviderCatalogPort):
    # `GET /tracks` takes 50 IDs at most, as documented before the Personal tier, which may take more
    _TRACKS_PER_CALL: Final[int] = 50

    def __init__(self, oauth_client: SpotifyOAuthAdapter, app_token: SpotifyAppToken, timeout: float) -> None:
        """
        Args:
            timeout: In seconds, for all the calls of one read, retries and waits for the rate limit included.
        """
        self._oauth_client = oauth_client
        self._app_token = app_token
        self._timeout = timeout

    async def get_album_covers(self, provider_ids: list[str]) -> dict[str, AlbumCover | None]:
        batches = itertools.batched(provider_ids, self._TRACKS_PER_CALL, strict=False)
        try:
            async with asyncio.timeout(self._timeout):
                covers = await asyncio.gather(*(self._get_covers(list(batch)) for batch in batches))
        except TimeoutError as e:
            logger.warning(f"Spotify album covers took more than {self._timeout}s, {len(provider_ids)} asked")
            raise ProviderRequestError("Spotify album covers timed out") from e
        except ValueError as e:  # a ValidationError, or an answer of another length than the request
            logger.exception("Spotify album covers in an unexpected shape")
            raise ProviderRequestError("Spotify album covers in an unexpected shape") from e
        except RateLimitRetry as e:
            raise ProviderRateLimitExceededError("Spotify rate limit exceeded after max retries") from e
        except (httpx.HTTPError, SpotifyTokenExpiredError) as e:
            raise ProviderRequestError("Spotify album covers failed") from e

        return {provider_id: cover for batch_covers in covers for provider_id, cover in batch_covers.items()}

    async def _get_covers(self, provider_ids: list[str]) -> dict[str, AlbumCover | None]:
        response = await self._get_tracks(provider_ids)
        tracks = SpotifyCatalogTracks.model_validate(response).tracks

        # Spotify answers in the order asked, and may relink an ID to another track: the keys come from the request.
        # An unknown ID gets None too, so that the cache spares Spotify the next ask.
        return {
            provider_id: to_domain_album_cover(track.album) if track is not None else None
            for provider_id, track in zip(provider_ids, tracks, strict=True)
        }

    async def _get_tracks(self, provider_ids: list[str]) -> dict[str, Any]:
        token = await self._app_token.get(self._oauth_client)
        try:
            return await self._call(token, provider_ids)
        except SpotifyTokenExpiredError:
            # Revoked before its expiry: a new one is asked once, a second refusal propagates
            self._app_token.discard(token)
            return await self._call(await self._app_token.get(self._oauth_client), provider_ids)

    async def _call(self, token: SpotifyToken, provider_ids: list[str]) -> dict[str, Any]:
        return await self._oauth_client.make_api_call(
            "GET",
            "/tracks",
            headers={"Authorization": f"{token.token_type} {token.access_token}"},
            params={"ids": ",".join(provider_ids)},
        )
