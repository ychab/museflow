import logging
import random
import uuid
from dataclasses import dataclass
from typing import Final

from museflow.application.inputs.explore import CreateExplorationPlaylistConfigInput
from museflow.application.outputs.progress import CandidatesFound
from museflow.application.outputs.progress import PicksMade
from museflow.application.outputs.progress import PlaylistCreated
from museflow.application.outputs.progress import StepStarted
from museflow.application.outputs.stats import ArtistStats
from museflow.application.ports.advisors.agent import AdvisorPort
from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.progress import ProgressPort
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.discovery import DiscoveryService
from museflow.application.services.llm_usage import LLMUsageService
from museflow.application.utils.discovery import filter_by_artist
from museflow.application.utils.discovery import get_dominant_genre_kept
from museflow.application.utils.discovery import rank_favourite_artists
from museflow.application.utils.discovery import select_tracks
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.track import Track
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import ProgressStep
from museflow.domain.exceptions import DiscoveryTrackNoNewError
from museflow.domain.utils.text import normalize_text
from museflow.domain.value_objects.blacklist import UserBlacklist
from museflow.domain.value_objects.taste import TrackPicked

logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class CreateExplorationPlaylistResult:
    playlist: Playlist | None
    title: str  # the playlist's, or the one a dry run would give it
    tracks: list[Track]


class CreateExplorationPlaylistUseCase:
    # An advisor may suggest nothing
    _DEFAULT_TITLE: Final[str] = "Explore"
    # The user's best-rated tracks of an artist shown to the advisor: what they love in them
    _LIKED_TRACKS_PER_ARTIST: Final[int] = 5

    def __init__(
        self,
        uow: UnitOfWorkPort,
        provider_library: ProviderLibraryPort,
        cover_cache: AlbumCoverCachePort,
        advisor: AdvisorPort,
        progress: ProgressPort,
    ) -> None:
        self._uow = uow
        self._advisor = advisor
        self._progress = progress
        self._discovery = DiscoveryService(uow=uow, provider_library=provider_library, cover_cache=cover_cache)
        self._llm_usage = LLMUsageService(uow=uow)

    async def create_playlist(
        self, user: User, config: CreateExplorationPlaylistConfigInput
    ) -> CreateExplorationPlaylistResult:
        """Creates a playlist of the catalogue tracks the user does not know, from their favourite artists.

        The favourites come from the user's data, with no advisor call: ratings first, then plays. Each round takes
        the next few of them, searches their whole catalogue, then asks the advisor to pick among their tracks the
        user does not know, guided by the tracks the user rated highest. Stops once `playlist_limit` tracks are kept
        after the per-artist cap, after `max_attempts` rounds, or once no favourite is left.

        Raises:
            DiscoveryTrackNoNewError: If no new tracks are found after all rounds.
        """
        async with self._uow as uow:
            blacklist = await uow.blacklist.get(user.id)
            liked = await uow.tracks.get_list(
                user_id=user.id,
                min_score=config.liked_tracks_score_threshold,
                limit=config.liked_tracks_limit,
            )
            artist_stats = await uow.tracks.get_artist_stats(user_id=user.id)

        artists = self._draw_artists(artist_stats, blacklist, config)

        # Each attempt saves what the advisor spent; an attempt cut short is saved here, its calls were billed too.
        run_id = uuid.uuid4()
        try:
            result = await self._explore(
                user,
                config,
                run_id,
                artists,
                blacklist,
                liked_tracks=[user_track.track for user_track in liked],
            )
        finally:
            if usages := self._advisor.pop_usages():
                await self._llm_usage.save(
                    user_id=user.id, run_id=run_id, operation=LLMOperation.EXPLORE, usages=usages
                )

        return result

    async def _explore(
        self,
        user: User,
        config: CreateExplorationPlaylistConfigInput,
        run_id: uuid.UUID,
        artists: list[str],
        blacklist: UserBlacklist,
        liked_tracks: list[Track],
    ) -> CreateExplorationPlaylistResult:
        tracks_picked: list[TrackPicked] = []
        # What the playlist would hold now: the loop stops on it, so a round cut by the per-artist cap needs another.
        tracks: list[Track] = []
        # Each round names all that is kept so far: the last name given covers the whole playlist.
        suggested_playlist_name = ""
        attempts_run = 0  # the attempts that went through their picks step, for the log

        for attempt in range(1, config.max_attempts + 1):
            start = (attempt - 1) * config.artists_per_attempt
            artists_now = artists[start : start + config.artists_per_attempt]
            if not artists_now:
                logger.debug(f"Attempt {attempt}/{config.max_attempts}: no favourite artist left, stopping")
                break

            await self._progress.publish(
                StepStarted(step=ProgressStep.DISCOVERY_SEARCH, attempt=attempt, max_attempts=config.max_attempts)
            )
            searches = await self._discovery.get_unknown_artist_tracks(
                user=user,
                artists=artists_now,
                # Their best-known tracks are the user's already: the catalogue search reaches the others.
                artists_deep=set(artists_now),
                blacklist=blacklist,
                fingerprints_kept={tp.track.fingerprint for tp in tracks_picked},
                artist_tracks_pages=config.catalogue_tracks_pages,
                catalogue_tracks_pages=config.catalogue_tracks_pages,
                concurrency=config.artist_tracks_concurrency,
            )
            await self._progress.publish(CandidatesFound(attempt=attempt, searches=searches))
            candidates = {search.artist: search.tracks for search in searches if search.tracks}

            tracks_picked_now: list[TrackPicked] = []
            if candidates:
                await self._progress.publish(StepStarted(step=ProgressStep.DISCOVERY_PICKS, attempt=attempt))
                picks = await self._advisor.pick_exploration_tracks(
                    candidates=candidates,
                    liked_tracks=self._group_liked_tracks(liked_tracks, artists=list(candidates)),
                    tracks_kept=tracks,
                    tracks_limit=config.picks_limit,
                    max_tracks_per_artist=config.max_tracks_per_artist,
                    prompt=config.prompt,
                )
                tracks_picked_now = picks.tracks
                suggested_playlist_name = picks.suggested_playlist_name or suggested_playlist_name

            # Saved once its advisor calls are done: a run killed during the next attempt keeps this one's cost.
            if usages := self._advisor.pop_usages():
                await self._llm_usage.save(
                    user_id=user.id, run_id=run_id, operation=LLMOperation.EXPLORE, usages=usages
                )

            attempts_run = attempt
            tracks_picked.extend(tracks_picked_now)
            tracks = select_tracks(
                tracks_picked=tracks_picked,
                max_tracks_per_artist=config.max_tracks_per_artist,
                playlist_limit=config.playlist_limit,
            )

            if candidates:
                await self._progress.publish(
                    PicksMade(attempt=attempt, picks=tracks_picked_now, tracks=tracks, target=config.playlist_limit)
                )

            logger.debug(
                f"Attempt {attempt}/{config.max_attempts}: +{len(tracks_picked_now)} tracks "
                f"(total: {len(tracks_picked)}, {len(tracks)} kept)",
                extra={"attempt": attempt, "total": len(tracks_picked), "kept": len(tracks)},
            )
            if len(tracks) >= config.playlist_limit:
                break

        if not tracks:
            raise DiscoveryTrackNoNewError()

        # The caller tells the user from the result
        if len(tracks) < config.playlist_limit:
            logger.info(
                f"playlist_limit not reached ({len(tracks)}/{config.playlist_limit}) after {attempts_run} attempt(s)",
                extra={"found": len(tracks), "target": config.playlist_limit, "attempts": attempts_run},
            )

        title = config.title or suggested_playlist_name or self._DEFAULT_TITLE

        if config.dry_run:
            logger.debug("Dry-run mode: skipping playlist creation.")
            return CreateExplorationPlaylistResult(playlist=None, title=title, tracks=tracks)

        await self._progress.publish(StepStarted(step=ProgressStep.PLAYLIST_CREATE))
        playlist = await self._discovery.create_playlist(
            title=title,
            type=PlaylistType.EXPLORE,
            tracks=tracks,
            dominant_genre=get_dominant_genre_kept(tracks_picked, tracks),
            run_id=run_id,
            prompt=config.prompt,
            job_id=config.job_id,
        )
        await self._progress.publish(PlaylistCreated(playlist=playlist))
        return CreateExplorationPlaylistResult(playlist=playlist, title=title, tracks=tracks)

    @staticmethod
    def _draw_artists(
        artist_stats: list[ArtistStats],
        blacklist: UserBlacklist,
        config: CreateExplorationPlaylistConfigInput,
    ) -> list[str]:
        """Returns the user's best favourite artists, not blacklisted, in a random order.

        Shuffled so that two runs start with other artists: the rounds take them in this order.
        """
        artists = [
            artist
            for artist in rank_favourite_artists(artist_stats, confidence=config.ratings_confidence)
            if normalize_text(artist) not in blacklist.artist_fingerprints
        ][: config.artists_limit]
        random.shuffle(artists)
        logger.debug(f"Favourite artists drawn: {len(artists)}", extra={"artists": len(artists)})
        return artists

    @classmethod
    def _group_liked_tracks(cls, liked_tracks: list[Track], artists: list[str]) -> dict[str, list[Track]]:
        """Returns the user's best-rated tracks crediting each artist, best first, for the artists with any."""
        liked_by_artist: dict[str, list[Track]] = {}

        for artist in artists:
            liked = filter_by_artist(artist=artist, tracks=liked_tracks, log_enabled=False)
            if liked:
                liked_by_artist[artist] = liked[: cls._LIKED_TRACKS_PER_ARTIST]

        return liked_by_artist
