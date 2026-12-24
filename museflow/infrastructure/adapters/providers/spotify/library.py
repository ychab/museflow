import asyncio
import itertools
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from typing import Final

from pydantic import ValidationError

from museflow import __project_name__
from museflow.application.outputs.track import TracksFound
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.const import TRACK_NAME_MAX_LENGTH
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.track import Track
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.exceptions import ProviderNoActiveDeviceError
from museflow.domain.exceptions import ProviderPageValidationError
from museflow.domain.exceptions import ProviderPlaybackRefusedError
from museflow.domain.exceptions import ProviderPremiumRequiredError
from museflow.domain.exceptions import ProviderSearchQueryInvalidError
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyApiError
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_album_cover
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_playlist
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_track
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.adapters.providers.spotify.queries import SpotifySearchArtistQuery
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyPage
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyPlaylist
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyTrack
from museflow.infrastructure.adapters.providers.spotify.session import SpotifyOAuthSessionClient
from museflow.infrastructure.adapters.providers.spotify.types import SPOTIFY_PLAYLIST_ITEMS_LIMIT
from museflow.infrastructure.adapters.providers.spotify.types import LocalUnsupported
from museflow.infrastructure.settings.spotify import spotify_settings
from museflow.infrastructure.utils.text import is_track_name_too_long

logger = logging.getLogger(__name__)


@dataclass
class SpotifyLibraryFactory:
    """Give it its own unit of work, not the one of the use case: a refresh happens in the middle of a remote call."""

    uow: UnitOfWorkPort
    oauth_client: SpotifyOAuthAdapter

    def create(self, user: User, auth_token: OAuthProviderUserToken) -> ProviderLibraryPort:
        return SpotifyLibraryAdapter(
            user=user,
            session_client=SpotifyOAuthSessionClient(
                user=user,
                auth_token=auth_token,
                uow=self.uow,
                oauth_client=self.oauth_client,
            ),
        )


class SpotifyLibraryAdapter(ProviderLibraryPort):
    # Tells our playlists apart in the user's library, whose list shows no description
    _PLAYLIST_NAME_PREFIX: Final[str] = "[MF]"

    def __init__(
        self,
        user: User,
        session_client: SpotifyOAuthSessionClient,
        search_concurrency: int = spotify_settings.SEARCH_CONCURRENCY,
    ) -> None:
        self.user = user
        self.session_client = session_client
        self.search_concurrency = search_concurrency

    # -------------------------------------------------------------------------
    # Public API
    # -------------------------------------------------------------------------

    @property
    def provider(self) -> MusicProvider:
        return MusicProvider.SPOTIFY

    async def search_artist_tracks(
        self,
        artist: str,
        max_pages: int,
        page_size: int = 10,
    ) -> TracksFound:
        query = SpotifySearchArtistQuery(artist=artist)
        found = await self._search_tracks(query, max_pages=max_pages, page_size=page_size)
        logger.debug(f"Search query {query.get_query()!r} returned {len(found.tracks)} track(s)")
        return found

    async def search_artist_catalogue(self, artist: str, max_pages: int) -> TracksFound:
        # One search per release year range, a few at a time not to hit the rate limit; gather keeps the ranges'
        # order. The ranges do not overlap: a track, on one album, comes from one range only.
        semaphore = asyncio.Semaphore(self.search_concurrency)
        searches = [
            asyncio.create_task(self._search_tracks_bounded(query, max_pages=max_pages, semaphore=semaphore))
            for query in SpotifySearchArtistQuery.by_release_years(artist=artist)
        ]

        try:
            results = await asyncio.gather(*searches)
        finally:
            # A failed search leaves the others running: cancel them (a no-op on those already done).
            for search in searches:
                search.cancel()

        found = TracksFound(
            tracks=[track for result in results for track in result.tracks],
            covers={provider_id: cover for result in results for provider_id, cover in result.covers.items()},
        )

        logger.debug(
            f"Catalogue search of {artist!r} returned {len(found.tracks)} track(s) over {len(searches)} year ranges"
        )
        return found

    async def create_playlist(
        self,
        title: str,
        type: PlaylistType,
        tracks: list[Track],
        is_public: bool = False,
    ) -> Playlist:
        data = await self._execute_request(
            method="POST",
            endpoint="/me/playlists",
            json_data={
                "name": f"{self._PLAYLIST_NAME_PREFIX} {title}",
                "public": is_public,
                "collaborative": False,
                "description": f"Auto-generated by {__project_name__}",
            },
        )
        spotify_playlist = SpotifyPlaylist.model_validate(data)

        all_uris = [
            f"spotify:track:{pid}" for track in tracks if (pid := track.get_provider_id(self.provider)) is not None
        ]
        for batch in itertools.batched(all_uris, SPOTIFY_PLAYLIST_ITEMS_LIMIT, strict=False):
            data = await self._execute_request(
                method="POST",
                endpoint=f"/playlists/{spotify_playlist.id}/items",
                json_data={"uris": list(batch)},
            )

        spotify_playlist.snapshot_id = data["snapshot_id"]

        return to_domain_playlist(spotify_playlist, title=title, user_id=self.user.id, type=type)

    async def delete_playlist(self, provider_playlist_id: str) -> None:
        await self._execute_request(
            method="DELETE",
            endpoint="/me/library",
            params={"uris": f"spotify:playlist:{provider_playlist_id}"},
        )

    async def play_track(self, track_provider_id: str, position_ms: int) -> None:
        # Accepted risk: Spotify answers a 204 even for an ID that does not exist, so no error tells that nothing plays
        await self._control_player(
            "/me/player/play",
            json_data={"uris": [f"spotify:track:{track_provider_id}"], "position_ms": position_ms},
        )

        # Workaround: Spotify's Android app ignores the position of the play. To remove once it honours it (#621).
        # Accepted risk: a seek that fails raises as a play that fails, though the track plays.
        if position_ms > 0:
            await self._control_player("/me/player/seek", params={"position_ms": position_ms})

    async def pause_playback(self) -> None:
        await self._control_player("/me/player/pause")

    # -------------------------------------------------------------------------
    # Core Logic
    # -------------------------------------------------------------------------

    async def _control_player(
        self,
        endpoint: str,
        params: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
    ) -> None:
        try:
            await self._execute_request(
                method="PUT",
                endpoint=endpoint,
                params=params,
                json_data=json_data,
                ignored_status_codes=frozenset({404, 403}),
            )
        except SpotifyApiError as e:
            if e.status_code == 404:
                raise ProviderNoActiveDeviceError("No active Spotify device") from e
            # Never seen on a real free account: Spotify documents the 403, not this reason. Should it send another
            # one, the refusal below still tells the user that nothing plays.
            if e.reason == "PREMIUM_REQUIRED":
                raise ProviderPremiumRequiredError("Spotify plays on a device for Premium accounts only") from e

            raise ProviderPlaybackRefusedError(f"Spotify refused the playback command (reason: {e.reason})") from e

    async def _fetch_pages(
        self,
        endpoint: str,
        page_model: type[SpotifyPage[SpotifyTrack]],
        page_processor: Callable[[SpotifyPage[SpotifyTrack], int], list[SpotifyTrack]],
        max_pages: int,
        method: str = "GET",
        params: dict[str, Any] | None = None,
        offset: int = 0,
        page_size: int = 50,
        log_prefix: str = "",
        response_key: str | None = None,
        ignored_status_codes: frozenset[int] | None = None,
    ) -> list[SpotifyTrack]:
        """Fetches the pages of a Spotify resource, until `max_pages` or an empty page.

        A short page does not end the walk. Seen in November 2026: for an `artist:"…"` search with a limit
        of 10, the first pages, up to about offset 90, hold 5 tracks with a `total` equal to that count, then the
        pages are full and the `total` real (142, later 242). No track is skipped: over those first pages the offset
        advances at half speed too (offset 10 returns the 6th to 10th tracks), so stepping by `page_size` reads the
        same tracks as a walk by 5. Once a short page comes with a consistent total again, a short page, or reaching
        the `total`, can end the walk.
        """
        items: list[SpotifyTrack] = []
        pages_count = 0

        while True:
            if pages_count >= max_pages:
                break

            data = await self._execute_request(
                method=method,
                endpoint=endpoint,
                params={
                    "offset": offset,
                    "limit": page_size,
                    **(params or {}),
                },
                ignored_status_codes=ignored_status_codes,
            )

            if response_key and response_key in data:
                data = data[response_key]

            try:
                page = page_model.model_validate(data)
            except ValidationError as e:
                has_local_files = any([error["type"] == LocalUnsupported for error in e.errors()])
                exc_msg = "Unsupported local files" if has_local_files else str(e)

                raise ProviderPageValidationError(
                    msg=f"{log_prefix} - Page validation error on {endpoint} (offset: {offset}): {exc_msg}",
                    code="unsupported_local_files" if has_local_files else None,
                ) from e

            items += page_processor(page, offset)
            pages_count += 1

            if not page.items:
                break

            offset += page_size

        return items

    async def _execute_request(
        self,
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
        ignored_status_codes: frozenset[int] | None = None,
    ) -> dict[str, Any]:
        return await self.session_client.execute(
            method=method,
            endpoint=endpoint,
            params=params,
            json_data=json_data,
            ignored_status_codes=ignored_status_codes,
        )

    async def _search_tracks(
        self,
        query: SpotifySearchArtistQuery,
        max_pages: int,
        page_size: int = 10,
    ) -> TracksFound:
        try:
            items = await self._fetch_pages(
                endpoint="/search",
                page_model=SpotifyPage[SpotifyTrack],
                page_processor=self._extract_search_tracks,
                page_size=page_size,
                max_pages=max_pages,
                log_prefix=f"[Search {query.get_query()!r}]",
                params={
                    "q": query.get_query(),
                    "type": "track",
                },
                response_key="tracks",
                ignored_status_codes=frozenset({400}),
            )
        except SpotifyApiError as e:
            # Only a 400 is let through: Spotify rejects the query itself (e.g. control characters in a name).
            raise ProviderSearchQueryInvalidError(
                f"Spotify rejected the search query for artist {query.artist!r}"
            ) from e

        # The album images come with each answer: handed over, they spare the covers a call of their own
        return TracksFound(
            tracks=[to_domain_track(item) for item in items],
            covers={item.id: to_domain_album_cover(item.album) for item in items},
        )

    async def _search_tracks_bounded(
        self,
        query: SpotifySearchArtistQuery,
        max_pages: int,
        semaphore: asyncio.Semaphore,
    ) -> TracksFound:
        async with semaphore:
            return await self._search_tracks(query, max_pages=max_pages)

    # -------------------------------------------------------------------------
    # Extractors
    # -------------------------------------------------------------------------

    def _extract_search_tracks(self, page: SpotifyPage[SpotifyTrack], *_: Any) -> list[SpotifyTrack]:
        items: list[SpotifyTrack] = []
        for item in filter(None, page.items):
            # The name and the primary artist make the fingerprint: a featuring or an album too long is left out
            # by the mapper, not the track
            if is_track_name_too_long(item.name, item.artists[0].name if item.artists else None):
                logger.warning(
                    f"Spotify track {item.id} skipped: a name over {TRACK_NAME_MAX_LENGTH} characters",
                    extra={"provider_id": item.id},
                )
                continue

            items.append(item)

        return items
