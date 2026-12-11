import uuid

from museflow.application.outputs.pagination import Page
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.entities.track import Track
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import SortOrder
from museflow.domain.enums import TrackOrderBy
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import PlaylistNotFoundError
from museflow.domain.exceptions import RateScoreInvalidError


class RateTrackUseCase:
    """Rates a user's tracks one at a time: each step is its own transaction, so every answer is saved at once.

    With a provider and its library, `play` starts each track on the user's device before it is rated.
    """

    def __init__(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider | None,
        uow: UnitOfWorkPort,
        provider_library: ProviderLibraryPort | None = None,
    ) -> None:
        self._user_id = user_id
        self._provider = provider
        self._uow = uow
        self._provider_library = provider_library

    async def reset_scores(self, source: TrackSource | None) -> int:
        """Clears the ratings and the rating skips of the tracks of the source; None clears those of every source."""
        async with self._uow as uow:
            return await uow.tracks.reset_score(user_id=self._user_id, source=source)

    async def find_history_tracks(self, limit: int, artist: str | None, offset: int = 0) -> Page[UserTrack]:
        """Lists the unrated history tracks not skipped for good, most played first."""
        async with self._uow as uow:
            tracks = await uow.tracks.get_list(
                user_id=self._user_id,
                source=TrackSource.HISTORY,
                unrated_only=True,
                exclude_rating_skipped=True,
                order=[(TrackOrderBy.PLAYED_COUNT, SortOrder.DESC)],
                offset=offset,
                limit=limit,
                artist_name=artist,
            )
            total = await uow.tracks.count(
                user_id=self._user_id,
                source=TrackSource.HISTORY,
                unrated_only=True,
                exclude_rating_skipped=True,
                artist_name=artist,
            )

        return Page(items=tracks, total=total, limit=limit, offset=offset)

    async def find_discovery_tracks(self, limit: int, offset: int = 0) -> Page[UserTrack]:
        """Lists the unrated discovery tracks, newest first."""
        async with self._uow as uow:
            tracks = await uow.tracks.get_list(
                user_id=self._user_id,
                source=TrackSource.DISCOVERY,
                unrated_only=True,
                order=[(TrackOrderBy.CREATED_AT, SortOrder.DESC)],
                offset=offset,
                limit=limit,
            )
            total = await uow.tracks.count(user_id=self._user_id, source=TrackSource.DISCOVERY, unrated_only=True)

        return Page(items=tracks, total=total, limit=limit, offset=offset)

    async def find_playlist_tracks(self, playlist_id: uuid.UUID) -> list[UserTrack]:
        """Lists every track of the playlist, rated or not.

        Raises:
            PlaylistNotFoundError: If the user has no such playlist.
        """
        async with self._uow as uow:
            playlist = await uow.playlists.get(self._user_id, playlist_id)

        if playlist is None:
            raise PlaylistNotFoundError()

        return playlist.tracks

    async def play(self, track: Track) -> None:
        """Starts the track on the user's device; does nothing for a track not linked to the provider.

        Raises:
            ProviderNoActiveDeviceError: If no device is currently active.
        """
        if self._provider is None or self._provider_library is None:
            raise ValueError("Playback needs a provider and its library")

        track_provider_id = track.get_provider_id(self._provider)
        if track_provider_id is not None:
            await self._provider_library.play_track(track_provider_id)

    async def rate(self, user_track_id: uuid.UUID, score: int) -> None:
        if not TRACK_SCORE_MIN <= score <= TRACK_SCORE_MAX:
            raise RateScoreInvalidError(f"Score must be between {TRACK_SCORE_MIN} and {TRACK_SCORE_MAX}, got {score}")
        async with self._uow as uow:
            await uow.tracks.rate(user_id=self._user_id, user_track_id=user_track_id, score=score)

    async def skip_rating(self, user_track_id: uuid.UUID) -> None:
        async with self._uow as uow:
            await uow.tracks.skip_rating(user_id=self._user_id, user_track_id=user_track_id)

    async def blacklist_track(self, name: str, artist_name: str) -> None:
        async with self._uow as uow:
            await uow.blacklist.add_track(user_id=self._user_id, name=name, artist_name=artist_name)

    async def blacklist_artist(self, artist_name: str) -> None:
        async with self._uow as uow:
            await uow.blacklist.add_artist(user_id=self._user_id, artist_name=artist_name)
