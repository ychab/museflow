import logging
import uuid
from dataclasses import dataclass
from typing import Final

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistConfigInput
from museflow.application.outputs.progress import CandidatesFound
from museflow.application.outputs.progress import PicksMade
from museflow.application.outputs.progress import PlaylistCreated
from museflow.application.outputs.progress import StepStarted
from museflow.application.outputs.progress import StrategyChosen
from museflow.application.ports.advisors.agent import AdvisorPort
from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.progress import ProgressPort
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.discovery import DiscoveryService
from museflow.application.services.llm_usage import LLMUsageService
from museflow.application.utils.discovery import get_dominant_genre_kept
from museflow.application.utils.discovery import select_tracks
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.entities.track import Track
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import ProgressStep
from museflow.domain.enums import SortOrder
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.enums import TrackOrderBy
from museflow.domain.exceptions import DiscoveryTrackNoNewError
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import TasteProfileStatusNotReadyError
from museflow.domain.value_objects.blacklist import UserBlacklist
from museflow.domain.value_objects.taste import DiscoveryArtistStrategy
from museflow.domain.value_objects.taste import TrackPicked
from museflow.domain.value_objects.track import TrackRejection
from museflow.domain.value_objects.track import TrackRejectionRule

logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class CreateDiscoveryPlaylistResult:
    playlist: Playlist | None
    title: str  # the playlist's, or the one a dry run would give it
    strategy: DiscoveryArtistStrategy
    tracks: list[Track]


class CreateDiscoveryPlaylistUseCase:
    # An advisor may suggest nothing
    _DEFAULT_TITLE: Final[str] = "Discovery"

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
        self,
        user: User,
        config: CreateDiscoveryPlaylistConfigInput,
    ) -> CreateDiscoveryPlaylistResult:
        """Creates a playlist of suggested tracks guided by the user's taste profile.

        Each attempt asks the advisor for artists, fetches their catalogue tracks the user does not know, then
        asks the advisor to pick among them, so that no title can be invented. Iterates up to `max_attempts` times,
        each time excluding the artists already asked, and stops once `playlist_limit` tracks are kept after the
        per-artist cap, or once no other artist is wanted: an attempt suggests none, or only artists whose own tracks
        the request asks for. Those are searched deeper and not capped.

        Returns:
            The playlist is None on a dry run.

        Raises:
            TasteProfileNotFoundError: If no matching taste profile is found.
            DiscoveryTrackNoNewError: If no new tracks are found after all attempts.
        """
        async with self._uow as uow:
            if config.profile_name is not None:
                profile = await uow.taste_profiles.get(user_id=user.id, name=config.profile_name)
            else:
                profile = await uow.taste_profiles.get_latest(user_id=user.id)

            if profile is None:
                raise TasteProfileNotFoundError()
            elif profile.status == TasteProfileStatus.BUILDING:
                raise TasteProfileStatusNotReadyError()

            blacklist = await uow.blacklist.get(user.id)
            liked = await uow.tracks.get_list(
                user_id=user.id,
                min_score=config.liked_tracks_score_threshold,
                limit=config.liked_tracks_limit,
            )
            disliked = await uow.tracks.get_list(
                user_id=user.id,
                max_score=config.disliked_tracks_score_threshold,
                exclude_rating_skipped=True,
                order=[(TrackOrderBy.SCORE, SortOrder.ASC)],
                limit=config.disliked_tracks_limit,
            )

            # A rating says it for sure, the skips only probably: the rejected tracks fill the room the ratings leave
            rejections: list[TrackRejection] = []
            if (rejections_limit := config.disliked_tracks_limit - len(disliked)) > 0:
                rejections = await uow.track_skips.get_rejections(
                    user_id=user.id, rule=TrackRejectionRule(), limit=rejections_limit
                )

            # Told from the first attempt on, so that it suggests fewer known tracks. It mirrors the
            # known-tracks filter, which drops any track of the library: if that filter changes, this count must
            # follow. The most played tracks were measured too: no gain, as 100 tracks barely cover a library of
            # thousands.
            covered_artists: dict[str, int] = {}
            if config.covered_artists_limit > 0:
                covered_artists = await uow.tracks.get_covered_artists(
                    user_id=user.id, limit=config.covered_artists_limit
                )

        # Each attempt saves what the advisor spent; an attempt cut short is saved here, its calls were billed too.
        run_id = uuid.uuid4()
        try:
            result = await self._discover(
                user,
                config,
                run_id,
                profile,
                blacklist,
                liked_tracks=[user_track.track for user_track in liked],
                disliked_tracks=[user_track.track for user_track in disliked]
                + [rejection.track for rejection in rejections],
                covered_artists=covered_artists,
            )
        finally:
            if usages := self._advisor.pop_usages():
                await self._llm_usage.save(
                    user_id=user.id,
                    run_id=run_id,
                    operation=LLMOperation.DISCOVER,
                    usages=usages,
                    profile_name=profile.name,
                )

        return result

    async def _discover(
        self,
        user: User,
        config: CreateDiscoveryPlaylistConfigInput,
        run_id: uuid.UUID,
        profile: TasteProfile,
        blacklist: UserBlacklist,
        liked_tracks: list[Track],
        disliked_tracks: list[Track],
        covered_artists: dict[str, int],
    ) -> CreateDiscoveryPlaylistResult:
        tracks_picked: list[TrackPicked] = []
        # What the playlist would hold now, where the loop stops: an attempt cut by the per-artist cap needs another.
        tracks: list[Track] = []
        strategy: DiscoveryArtistStrategy | None = None
        # The artists asked in earlier attempts, not to be suggested again.
        artists_asked: list[str] = []
        # The artists whose own tracks the request asks for, kept over the attempts: their tracks stay uncapped.
        artists_requested: set[str] = set()
        attempts_run = 0  # the attempts that went through their picks step, for the log

        for attempt in range(1, config.max_attempts + 1):
            await self._progress.publish(
                StepStarted(step=ProgressStep.DISCOVERY_ARTISTS, attempt=attempt, max_attempts=config.max_attempts)
            )
            strategy_now = await self._advisor.get_discovery_artists(
                profile=profile,
                artists_limit=config.advisor_limit,
                locale=user.locale,
                prompt=config.prompt,
                focus=config.focus,
                excluded_artists=list(artists_asked) or None,
                blacklisted_artists=blacklist.artist_names or None,
                blacklisted_tracks=blacklist.track_display_strings or None,
                liked_tracks=liked_tracks,
                disliked_tracks=disliked_tracks,
                covered_artists=covered_artists or None,
            )
            # No artist left: a request naming only artists already got them, another attempt would be paid for
            # nothing. The previous strategy is kept, as it chose the tracks.
            if not strategy_now.artists and strategy is not None:
                logger.debug(f"Attempt {attempt}/{config.max_attempts}: no artist left to suggest, stopping")
                break
            strategy = strategy_now

            artists_asked.extend(artist.name for artist in strategy.artists)
            artists_requested.update(artist.name for artist in strategy.artists if artist.requested)
            logger.debug(
                f"Discovery strategy: '{strategy.strategy_label}' ({len(strategy.artists)} artists)",
                extra={"strategy_label": strategy.strategy_label, "artists": len(strategy.artists)},
            )
            # After its log line, which shows above the display's line of the step
            await self._progress.publish(StrategyChosen(attempt=attempt, strategy=strategy))

            await self._progress.publish(StepStarted(step=ProgressStep.DISCOVERY_SEARCH, attempt=attempt))
            searches = await self._discovery.get_unknown_artist_tracks(
                user=user,
                artists=[artist.name for artist in strategy.artists],
                # Their own tracks are what the request asks for: the catalogue search reaches past the best-known.
                artists_deep={artist.name for artist in strategy.artists if artist.requested},
                blacklist=blacklist,
                fingerprints_kept={tp.track.fingerprint for tp in tracks_picked},
                artist_tracks_pages=config.artist_tracks_pages,
                catalogue_tracks_pages=config.requested_artist_tracks_pages,
                concurrency=config.artist_tracks_concurrency,
            )
            await self._progress.publish(CandidatesFound(attempt=attempt, searches=searches))
            candidates = {search.artist: search.tracks for search in searches if search.tracks}

            tracks_picked_now: list[TrackPicked] = []
            if candidates:
                await self._progress.publish(StepStarted(step=ProgressStep.DISCOVERY_PICKS, attempt=attempt))
                tracks_picked_now = await self._advisor.pick_discovery_tracks(
                    strategy=strategy,
                    candidates=candidates,
                    tracks_limit=config.advisor_limit,
                    max_tracks_per_artist=config.max_tracks_per_artist,
                    prompt=config.prompt,
                    focus=config.focus,
                )

            # Saved once its advisor calls are done: a run killed during the next attempt keeps this one's cost.
            if usages := self._advisor.pop_usages():
                await self._llm_usage.save(
                    user_id=user.id,
                    run_id=run_id,
                    operation=LLMOperation.DISCOVER,
                    usages=usages,
                    profile_name=profile.name,
                )

            attempts_run = attempt
            tracks_picked.extend(tracks_picked_now)
            # The artists the request asks for are the playlist itself: no cap.
            tracks = select_tracks(
                tracks_picked=tracks_picked,
                max_tracks_per_artist=config.max_tracks_per_artist,
                playlist_limit=config.playlist_limit,
                uncapped_artists=artists_requested,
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
            # Only artists the request asks for: it names no other, and theirs were searched as deep as configured.
            if all(artist.requested for artist in strategy.artists):
                logger.debug(f"Attempt {attempt}/{config.max_attempts}: only requested artists, stopping")
                break

        # strategy is None only if no attempt ran, which CreateDiscoveryPlaylistConfigInput forbids (max_attempts >= 1)
        if strategy is None or not tracks:
            raise DiscoveryTrackNoNewError()

        # The caller tells the user from the result
        if len(tracks) < config.playlist_limit:
            logger.info(
                f"playlist_limit not reached ({len(tracks)}/{config.playlist_limit}) after {attempts_run} attempt(s)",
                extra={"found": len(tracks), "target": config.playlist_limit, "attempts": attempts_run},
            )

        title = config.title or strategy.suggested_playlist_name or self._DEFAULT_TITLE

        if config.dry_run:
            logger.debug("Dry-run mode: skipping playlist creation.")
            return CreateDiscoveryPlaylistResult(playlist=None, title=title, strategy=strategy, tracks=tracks)

        await self._progress.publish(StepStarted(step=ProgressStep.PLAYLIST_CREATE))
        playlist = await self._discovery.create_playlist(
            title=title,
            type=PlaylistType.DISCOVERY,
            tracks=tracks,
            dominant_genre=get_dominant_genre_kept(tracks_picked, tracks),
            run_id=run_id,
            profile=profile,
            reasoning=strategy.reasoning,
            prompt=config.prompt,
            focus=config.focus,
            job_id=config.job_id,
        )
        await self._progress.publish(PlaylistCreated(playlist=playlist))
        return CreateDiscoveryPlaylistResult(playlist=playlist, title=title, strategy=strategy, tracks=tracks)
