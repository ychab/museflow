import asyncio
import itertools
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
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
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyCatalogTrackDuration
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyCatalogTracks
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyToken
from museflow.infrastructure.adapters.providers.spotify.token import SpotifyAppToken

logger = logging.getLogger(__name__)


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
        async with self._read_within_timeout("album covers", asked=len(provider_ids)):
            covers = await asyncio.gather(*(self._get_covers(list(batch)) for batch in batches))

        return {provider_id: cover for batch_covers in covers for provider_id, cover in batch_covers.items()}

    async def get_track_duration_ms(self, provider_id: str) -> int:
        async with self._read_within_timeout("track duration", asked=1):
            response = await self._get(f"/tracks/{provider_id}")
            track = SpotifyCatalogTrackDuration.model_validate(response)

        return track.duration_ms

    @asynccontextmanager
    async def _read_within_timeout(self, what: str, asked: int) -> AsyncIterator[None]:
        """Bounds a read of the catalogue, and turns its failures into the errors of the port."""
        try:
            async with asyncio.timeout(self._timeout):
                yield
        except TimeoutError as e:
            logger.warning(f"Spotify {what} took more than {self._timeout}s, {asked} asked")
            raise ProviderRequestError(f"Spotify {what} timed out") from e
        except ValueError as e:  # a ValidationError, or an answer of another length than the request
            logger.exception(f"Spotify {what} in an unexpected shape")
            raise ProviderRequestError(f"Spotify {what} in an unexpected shape") from e
        except RateLimitRetry as e:
            raise ProviderRateLimitExceededError("Spotify rate limit exceeded after max retries") from e
        except (httpx.HTTPError, SpotifyTokenExpiredError) as e:
            raise ProviderRequestError(f"Spotify {what} failed") from e

    async def _get_covers(self, provider_ids: list[str]) -> dict[str, AlbumCover | None]:
        response = await self._get("/tracks", params={"ids": ",".join(provider_ids)})
        tracks = SpotifyCatalogTracks.model_validate(response).tracks

        # Spotify answers in the order asked, and may relink an ID to another track: the keys come from the request.
        # An unknown ID gets None too, so that the cache spares Spotify the next ask.
        return {
            provider_id: to_domain_album_cover(track.album) if track is not None else None
            for provider_id, track in zip(provider_ids, tracks, strict=True)
        }

    async def _get(self, endpoint: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        token = await self._app_token.get(self._oauth_client)
        try:
            return await self._call(token, endpoint, params)
        except SpotifyTokenExpiredError:
            # Revoked before its expiry: a new one is asked once, a second refusal propagates
            self._app_token.discard(token)
            return await self._call(await self._app_token.get(self._oauth_client), endpoint, params)

    async def _call(self, token: SpotifyToken, endpoint: str, params: dict[str, str] | None) -> dict[str, Any]:
        return await self._oauth_client.make_api_call(
            "GET",
            endpoint,
            headers={"Authorization": f"{token.token_type} {token.access_token}"},
            params=params,
        )
