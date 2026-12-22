import asyncio
import logging
import uuid
from dataclasses import replace

from museflow.application.outputs.track import TracksFound
from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.utils.discovery import drop_tracks_known_by_credits
from museflow.application.utils.discovery import filter_by_artist
from museflow.application.utils.discovery import is_live_or_medley
from museflow.application.utils.discovery import keep_new_tracks
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.entities.track import Track
from museflow.domain.entities.track import UserTrack
from museflow.domain.entities.user import User
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import GenreTag
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import CacheUnavailableError
from museflow.domain.exceptions import ProviderSearchQueryInvalidError
from museflow.domain.utils.text import get_fingerprint_title
from museflow.domain.value_objects.blacklist import UserBlacklist
from museflow.domain.value_objects.taste import ArtistSearch
from museflow.domain.value_objects.track import AlbumCover
from museflow.domain.value_objects.track import TrackRejectionRule

logger = logging.getLogger(__name__)


class DiscoveryService:
    """The steps shared by the use cases building a playlist from artists' catalogues: `discover` and `explore`."""

    def __init__(
        self,
        uow: UnitOfWorkPort,
        provider_library: ProviderLibraryPort,
        cover_cache: AlbumCoverCachePort,
    ) -> None:
        self._uow = uow
        self._provider_library = provider_library
        self._cover_cache = cover_cache

    async def get_unknown_artist_tracks(
        self,
        user: User,
        artists: list[str],
        artists_deep: set[str],
        blacklist: UserBlacklist,
        fingerprints_kept: set[str],
        artist_tracks_pages: int,
        catalogue_tracks_pages: int,
        concurrency: int,
    ) -> list[ArtistSearch]:
        """Returns the search of each artist, in the artists' order, with the catalogue tracks the user does not know.

        The `artists_deep` get the catalogue search, `catalogue_tracks_pages` per query; the others the plain search,
        `artist_tracks_pages` deep. A track is kept only when it credits the artist, and is neither blacklisted nor in
        `fingerprints_kept` (kept by an earlier round). The `artists_deep` are the ones whose original tracks are
        wanted: their live recordings and medleys are left out too.

        The album covers of the tracks returned are kept in the cover cache, so that the playlist built from them shows
        its covers without asking the provider again.
        """
        # Searched concurrently, a few at a time not to hit the rate limit; gather keeps the artists' order, so the
        # first artist still keeps a track two of them share.
        semaphore = asyncio.Semaphore(concurrency)
        searches = [
            asyncio.create_task(
                self._search_artist_tracks(
                    artist=artist,
                    max_pages=catalogue_tracks_pages if artist in artists_deep else artist_tracks_pages,
                    deep=artist in artists_deep,
                    semaphore=semaphore,
                )
            )
            for artist in artists
        ]

        try:
            results = await asyncio.gather(*searches)
        finally:
            # A failed search leaves the others running: cancel them.
            for search in searches:
                search.cancel()

        artist_searches: list[ArtistSearch] = []
        covers: dict[str, AlbumCover | None] = {}
        fingerprints_seen = set(fingerprints_kept)

        for artist, result in zip(artists, results, strict=True):
            if result is None:
                artist_searches.append(ArtistSearch(artist=artist, rejected=True))
                continue

            tracks = result.tracks
            covers |= result.covers

            tracks_matched = filter_by_artist(artist=artist, tracks=tracks)
            tracks_wanted = tracks_matched
            if artist in artists_deep:
                tracks_wanted = [track for track in tracks_matched if not is_live_or_medley(track)]

            kept = keep_new_tracks(tracks=tracks_wanted, blacklist=blacklist, fingerprints_seen=fingerprints_seen)
            fingerprints_seen.update(track.fingerprint for track in kept)
            artist_searches.append(
                ArtistSearch(artist=artist, found=len(tracks), matched=len(tracks_matched), tracks=kept)
            )

        # Known tracks dropped locally: the advisor never sees them, so it cannot pick them.
        tracks_unknown = await self._drop_known_tracks(
            user=user,
            tracks=[track for search in artist_searches for track in search.tracks],
        )
        fingerprints_unknown = {track.fingerprint for track in tracks_unknown}
        artist_searches = [
            replace(search, tracks=[track for track in search.tracks if track.fingerprint in fingerprints_unknown])
            for search in artist_searches
        ]

        await self._cache_covers(tracks=tracks_unknown, covers=covers)

        found = sum(search.found for search in artist_searches)
        matched = sum(search.matched for search in artist_searches)
        artists_left = sum(1 for search in artist_searches if search.tracks)
        logger.debug(
            f"Artist tracks: {found} found, {matched} by the artist, {len(tracks_unknown)} unknown "
            f"({artists_left}/{len(artists)} artists left)",
            extra={"found": found, "matched": matched, "unknown": len(tracks_unknown), "artists": artists_left},
        )
        return artist_searches

    async def create_playlist(
        self,
        *,
        title: str,
        type: PlaylistType,
        tracks: list[Track],
        run_id: uuid.UUID,
        dominant_genre: GenreTag | None,
        profile: TasteProfile | None = None,
        reasoning: str | None = None,
        prompt: str | None = None,
        focus: DiscoveryFocus | None = None,
        job_id: uuid.UUID | None = None,
    ) -> Playlist:
        """Creates the playlist on the provider, then saves it with its tracks, as discoveries the next runs exclude.

        The LLM usage the run (`run_id`) saved attempt by attempt is linked to the playlist in the same transaction.
        """
        # Remote first: if the provider call fails, nothing has been written locally.
        playlist = await self._provider_library.create_playlist(title=title, type=type, tracks=tracks)

        discovery_tracks = [
            UserTrack(user_id=playlist.user_id, track=track, source=TrackSource.DISCOVERY) for track in tracks
        ]

        # One block: the discovery tracks and their local playlist are saved together, or not at all.
        async with self._uow as uow:
            tracks_saved, _ = await uow.tracks.bulk_upsert(discovery_tracks, batch_size=100)

            playlist = replace(
                playlist,
                dominant_genre=dominant_genre,
                profile_id=profile.id if profile else None,
                profile_name=profile.name if profile else None,
                reasoning=reasoning,
                prompt=prompt,
                focus=focus,
                job_id=job_id,
                tracks=[tracks_saved[track.fingerprint] for track in tracks],
            )

            playlist = await uow.playlists.create(playlist)
            await uow.llm_usage.link_playlist(user_id=playlist.user_id, run_id=run_id, playlist_id=playlist.id)

        return playlist

    async def _search_artist_tracks(
        self,
        artist: str,
        max_pages: int,
        deep: bool,
        semaphore: asyncio.Semaphore,
    ) -> TracksFound | None:
        """Returns the catalogue tracks found for the artist, or None if the provider rejected its search query."""
        async with semaphore:
            try:
                # The search ranks by popularity: for an artist searched deep, the first results are their best-known
                # tracks, likely known to the user already.
                if deep:
                    return await self._provider_library.search_artist_catalogue(artist=artist, max_pages=max_pages)
                return await self._provider_library.search_artist_tracks(artist=artist, max_pages=max_pages)
            except ProviderSearchQueryInvalidError:
                # One malformed name must not end the run: the other artists, and the advisor call paid, are kept.
                logger.warning(f"Artist skipped, its search query was rejected: {artist!r}")
                return None

    async def _cache_covers(self, tracks: list[Track], covers: dict[str, AlbumCover | None]) -> None:
        provider = self._provider_library.provider

        covers_kept = {
            provider_id: covers[provider_id]
            for track in tracks
            if (provider_id := track.get_provider_id(provider)) in covers
        }
        if not covers_kept:
            return

        try:
            await self._cover_cache.set_many(provider, covers_kept)
        except CacheUnavailableError:
            # A cover is never worth failing a playlist: its first display asks the provider instead
            logger.warning(f"Album cover cache unavailable, {len(covers_kept)} covers not kept", exc_info=True)

    async def _drop_known_tracks(self, user: User, tracks: list[Track]) -> list[Track]:
        if not tracks:
            return []

        library_tracks: list[UserTrack] = []
        fingerprints = [track.fingerprint for track in tracks]

        async with self._uow as uow:
            known_identifiers = await uow.tracks.get_known_identifiers(user_id=user.id, fingerprints=fingerprints)
            # Heard and turned down: as known as a track of the library, though it never joins it
            rejections = await uow.track_skips.get_rejections(
                user_id=user.id, rule=TrackRejectionRule(), fingerprints=fingerprints
            )

            fingerprints_rejected = {rejection.track.fingerprint for rejection in rejections}
            tracks_unknown: list[Track] = []

            for track in tracks:
                if known_identifiers.is_known(track) or track.fingerprint in fingerprints_rejected:
                    logger.debug(f"Excluded {str(track)!r}")
                    continue
                tracks_unknown.append(track)

            # The fingerprint holds the first artist only: the same song credited in another order is caught by its
            # title, among the tracks the fingerprint let through only.
            if tracks_unknown:
                library_tracks = await uow.tracks.get_list(
                    user_id=user.id,
                    titles=sorted({get_fingerprint_title(track.fingerprint) for track in tracks_unknown}),
                )

        return drop_tracks_known_by_credits(
            tracks=tracks_unknown,
            library_tracks=[user_track.track for user_track in library_tracks],
        )
