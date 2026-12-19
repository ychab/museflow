import uuid
from abc import ABC
from abc import abstractmethod
from datetime import date
from datetime import datetime

from museflow.application.outputs.pagination import TrackPageKey
from museflow.application.outputs.stats import ArtistStats
from museflow.application.outputs.stats import LibraryStats
from museflow.application.outputs.stats import TagStats
from museflow.domain.entities.track import Track
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTag
from museflow.domain.enums import GenreTier
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.domain.types import LocaleCode
from museflow.domain.types import TrackOrdering
from museflow.domain.value_objects.track import TrackKnownIdentifiers


class TrackRepository(ABC):
    @abstractmethod
    async def get_list(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider | None = None,
        min_score: int | None = None,
        max_score: int | None = None,
        source: TrackSource | None = None,
        unrated_only: bool = False,
        exclude_rating_skipped: bool = False,
        rating_skipped_only: bool = False,
        artist_name: str | None = None,
        played_first_min: date | None = None,
        played_first_max: date | None = None,
        played_last_min: date | None = None,
        played_last_max: date | None = None,
        exclude_ids: list[uuid.UUID] | None = None,
        titles: list[str] | None = None,
        genres: list[GenreTag] | None = None,
        moods: list[MoodTag] | None = None,
        locales: list[LocaleCode] | None = None,
        order: TrackOrdering | None = None,
        offset: int | None = None,
        limit: int | None = None,
    ) -> list[UserTrack]:
        """Returns the user's tracks matching every filter given; a filter left to None filters nothing.

        Args:
            order: Oldest created first by default, best score first with `min_score`, so that `limit` keeps the
                best. RANDOM goes alone. NULLs sort last whatever the direction.
            artist_name: The primary artist, case ignored.
            titles: Normalized titles, whatever the artists; an empty list matches no track.
            genres: Tracks with any of them; `moods` and `locales` likewise.
        """
        ...

    @abstractmethod
    async def get_catalog(
        self,
        fingerprints: list[str] | None = None,
        missing_fields: frozenset[EnrichField] | None = None,
        limit: int | None = None,
    ) -> list[Track]:
        """Returns the tracks of the catalog, whoever listens to them, oldest created first.

        Args:
            fingerprints: When set, only those tracks; an empty list matches none.
            missing_fields: When set, only the tracks missing at least one of them.
        """
        ...

    @abstractmethod
    async def count(
        self,
        user_id: uuid.UUID,
        source: TrackSource | None = None,
        unrated_only: bool = False,
        exclude_rating_skipped: bool = False,
        artist_name: str | None = None,
    ) -> int:
        """Returns how many tracks `get_list` finds with the same filters, all pages together."""
        ...

    @abstractmethod
    async def search(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider | None = None,
        artist: str | None = None,
        name: str | None = None,
        source: TrackSource | None = None,
        user_track_id: uuid.UUID | None = None,
        after: TrackPageKey | None = None,
        limit: int | None = None,
    ) -> list[UserTrack]:
        """Searches a user's tracks, sorted by name then ID.

        Args:
            artist: When set, only the tracks whose primary artist contains it, ignoring case.
            name: When set, only the tracks whose name contains it, ignoring case.
            user_track_id: When set, only that track, if it is the user's.
            after: When set, only the tracks sorted after this key: the page that follows it.
            limit: The most tracks to return; all of them when None.
        """
        ...

    @abstractmethod
    async def get_known_identifiers(self, user_id: uuid.UUID, fingerprints: list[str]) -> TrackKnownIdentifiers:
        """Returns those of the fingerprints the user already has a track of."""
        ...

    @abstractmethod
    async def get_covered_artists(self, user_id: uuid.UUID, limit: int) -> dict[str, int]:
        """Returns the primary artists the user owns the most tracks of, with their track count, most first.

        A coverage, not a preference: every track counts, whatever its plays or score, as the known-tracks filter
        drops any track of the library.
        """
        ...

    @abstractmethod
    async def get_artist_stats(
        self,
        user_id: uuid.UUID,
        source: TrackSource | None = None,
        score_min: int | None = None,
        score_max: int | None = None,
    ) -> list[ArtistStats]:
        """Returns the track count, plays and ratings of each primary artist of the user, in no particular order.

        The score bounds only narrow the ratings (`rated_count`, `rated_sum`): every track of the artist still counts
        in `track_count` and `plays_count`, rated or not.
        """
        ...

    @abstractmethod
    async def get_tag_stats(
        self,
        user_id: uuid.UUID,
        field: EnrichField,
        tier: GenreTier | None = None,
        source: TrackSource | None = None,
        score_min: int | None = None,
        score_max: int | None = None,
    ) -> list[TagStats]:
        """Returns the track count, plays and ratings of each tag of `field` on the user's tracks, in no order.

        A track counts once in each of its tags; `tier` (genres only) keeps the genre at that position. The score
        bounds narrow the ratings only, as in `get_artist_stats`. Tracks without a tag are not counted.
        """
        ...

    @abstractmethod
    async def get_library_stats(
        self,
        user_id: uuid.UUID,
        field: EnrichField,
        source: TrackSource | None = None,
        score_min: int | None = None,
        score_max: int | None = None,
    ) -> LibraryStats:
        """Returns the totals of all the user's tracks, and how many have no tag of `field` (not enriched).

        The score bounds narrow the ratings only, as in `get_artist_stats`.
        """
        ...

    @abstractmethod
    async def rank_for_enrichment(
        self,
        missing_fields: frozenset[EnrichField] | None = None,
        fingerprints: list[str] | None = None,
        listener_id: uuid.UUID | None = None,
        max_tracks_per_listener: int | None = None,
        limit: int | None = None,
    ) -> list[uuid.UUID]:
        """Returns the IDs of the catalog's tracks no run holds, the most worth enriching first.

        Each listener ranks their tracks by plays, over their whole library, and a track scores the sum of `1 / rank`
        over its listeners: a shared track goes up, and the favourite of a listener with rare tastes stays high.

        Args:
            missing_fields: When set, only the tracks missing at least one of them.
            fingerprints: When set, only those tracks; an empty list matches none.
            listener_id: When set, only the tracks of this listener's library, ranked by their plays alone.
            max_tracks_per_listener: When set, only the tracks among a listener's most played: a track without a
                listener is left out. When None, those come last.
        """
        ...

    @abstractmethod
    async def claim_for_enrichment(
        self,
        track_ids: list[uuid.UUID],
        until: datetime,
        missing_fields: frozenset[EnrichField] | None = None,
    ) -> list[Track]:
        """Holds the tracks no other run holds until `until`, and returns them: two runs never pay the same track.

        Args:
            missing_fields: When set, only the tracks still missing at least one of them, checked under the lock.
        """
        ...

    @abstractmethod
    async def release_for_enrichment(self, track_ids: list[uuid.UUID], until: datetime) -> None:
        """Frees for the next run at once the tracks the batch still holds.

        Args:
            until: The hold set by the claim, its fencing token: a track whose hold expired and another run took over
                keeps that run's.
        """
        ...

    @abstractmethod
    async def bulk_upsert_catalog(self, tracks: list[Track], batch_size: int) -> dict[str, uuid.UUID]:
        """Adds to the catalog the tracks it lacks, found by fingerprint, without adding them to any library.

        A track already in the catalog keeps its name, artists, album and tags, and gains the provider links it lacks.

        Returns:
            The catalog's ID of each track, by fingerprint.
        """
        ...

    @abstractmethod
    async def bulk_upsert(self, user_tracks: list[UserTrack], batch_size: int) -> tuple[dict[str, UserTrack], int]:
        """Adds the tracks to their user's library, and to the catalog those it lacks, found by fingerprint.

        A track already in the catalog keeps its name, artists, album and tags, shared by all its listeners, and gains
        the provider links it lacks. One already in the user's library keeps its rating and its rating skip.

        Returns:
            The tracks given, by fingerprint, with the IDs they are saved under (the existing rows' on a conflict),
            and how many are new to the user, whether the catalog had them or not.
        """
        ...

    @abstractmethod
    async def bulk_update(self, tracks: list[Track], fields: frozenset[EnrichField]) -> None:
        """Writes only `fields` of the catalog's tracks, found by their id, for all their listeners.

        A tag is replaced, never emptied: no genre, no mood or None locales leave those the track has, paid for. Empty
        locales are an answer (no sung language), and are written. Of two runs at once, the last one wins.
        """
        ...

    @abstractmethod
    async def rate(self, user_id: uuid.UUID, user_track_id: uuid.UUID, score: int) -> None:
        """Saves the user's rating of the track, which clears its rating skip.

        Raises:
            TrackNotFoundError: If the track is not found for this user.
        """
        ...

    @abstractmethod
    async def skip_rating(self, user_id: uuid.UUID, user_track_id: uuid.UUID) -> None:
        """Skips the rating of the track for good: the rating queues no longer offer it.

        Raises:
            TrackNotFoundError: If the track is not found for this user.
        """
        ...

    @abstractmethod
    async def reset_score(self, user_id: uuid.UUID, source: TrackSource | None) -> int:
        """Clears the rating and the rating skip of the user's tracks of the source (None: of every source), and
        returns how many had one."""
        ...

    @abstractmethod
    async def delete(
        self,
        user_id: uuid.UUID,
        user_track_ids: list[uuid.UUID],
        provider: MusicProvider | None = None,
    ) -> int:
        """Deletes the given tracks of a user; the ids of another user's tracks are ignored.

        Args:
            provider: When set, only the tracks linked to it.

        Returns:
            The number of deleted tracks.
        """
        ...

    @abstractmethod
    async def purge(self, user_id: uuid.UUID, provider: MusicProvider | None = None) -> int:
        """Deletes every track of a user, or only those linked to the provider when it is set.

        Returns:
            The number of deleted tracks.
        """
        ...
