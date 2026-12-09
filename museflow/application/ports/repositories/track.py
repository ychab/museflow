import uuid
from abc import ABC
from abc import abstractmethod
from datetime import date

from museflow.application.outputs.pagination import TrackPageKey
from museflow.application.outputs.stats import ArtistStats
from museflow.application.outputs.stats import LibraryStats
from museflow.application.outputs.stats import TagStats
from museflow.domain.entities.track import Track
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
        exclude_skipped: bool = False,
        score_skipped_only: bool = False,
        artist_name: str | None = None,
        played_first_min: date | None = None,
        played_first_max: date | None = None,
        played_last_min: date | None = None,
        played_last_max: date | None = None,
        exclude_ids: list[uuid.UUID] | None = None,
        fingerprints: list[str] | None = None,
        titles: list[str] | None = None,
        missing_fields: frozenset[EnrichField] | None = None,
        genres: list[GenreTag] | None = None,
        moods: list[MoodTag] | None = None,
        locales: list[LocaleCode] | None = None,
        order: TrackOrdering | None = None,
        offset: int | None = None,
        limit: int | None = None,
    ) -> list[Track]:
        """Returns the user's tracks matching every filter given; a filter left to None filters nothing.

        Args:
            order: Oldest created first by default, best score first with `min_score`, so that `limit` keeps the
                best. RANDOM goes alone. NULLs sort last whatever the direction.
            artist_name: The primary artist, case ignored.
            fingerprints: An empty list matches no track.
            titles: Normalized titles, whatever the artists; an empty list matches no track.
            missing_fields: Tracks missing at least one of them.
            genres: Tracks with any of them; `moods` and `locales` likewise.
        """
        ...

    @abstractmethod
    async def count(
        self,
        user_id: uuid.UUID,
        source: TrackSource | None = None,
        unrated_only: bool = False,
        exclude_skipped: bool = False,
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
        track_id: uuid.UUID | None = None,
        after: TrackPageKey | None = None,
        limit: int | None = None,
    ) -> list[Track]:
        """Searches a user's tracks, sorted by name then ID.

        Args:
            artist: When set, only the tracks whose primary artist contains it, ignoring case.
            name: When set, only the tracks whose name contains it, ignoring case.
            track_id: When set, only that track, if it is the user's.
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
    async def bulk_upsert(self, tracks: list[Track], batch_size: int) -> tuple[dict[str, uuid.UUID], int]:
        """Inserts the tracks, or updates the user's track of the same fingerprint.

        The enrichment and the user's decisions (skip) are never overwritten, so that a re-import keeps them:
        `bulk_update` writes them.

        Returns:
            The row ID of each track by fingerprint, the existing row's on a conflict, and how many rows were created.
        """
        ...

    @abstractmethod
    async def bulk_update(self, tracks: list[Track], fields: frozenset[EnrichField]) -> None:
        """Writes only `fields` of the tracks, found by their id."""
        ...

    @abstractmethod
    async def rate(self, user_id: uuid.UUID, track_id: uuid.UUID, score: int) -> None:
        """Saves the user's rating of the track, which is then no longer skipped.

        Raises:
            TrackNotFoundError: If the track is not found for this user.
        """
        ...

    @abstractmethod
    async def skip(self, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        """Skips the track for good: the rating queues no longer offer it.

        Raises:
            TrackNotFoundError: If the track is not found for this user.
        """
        ...

    @abstractmethod
    async def reset_score(self, user_id: uuid.UUID, source: TrackSource | None) -> int:
        """Clears the rating and the skip of the user's tracks of the source (None: of every source), and returns how
        many had one."""
        ...

    @abstractmethod
    async def reset_enrichment(self, user_id: uuid.UUID, fields: frozenset[EnrichField]) -> int:
        """Clears the enrichment fields of every track of a user, so that an enrichment fills them all again.

        Returns:
            The number of tracks of the user.
        """
        ...

    @abstractmethod
    async def unlink_provider(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider,
        track_ids: list[uuid.UUID] | None = None,
    ) -> list[uuid.UUID]:
        """Removes the provider link from a user's tracks, keeping their other links.

        Args:
            track_ids: All the user's tracks when None.

        Returns:
            The ids of the tracks left with no provider link, for the caller to delete.
        """
        ...

    @abstractmethod
    async def delete(self, user_id: uuid.UUID, track_ids: list[uuid.UUID]) -> int:
        """Deletes the given tracks of a user; the ids of another user's tracks are ignored.

        Returns:
            The number of deleted tracks.
        """
        ...

    @abstractmethod
    async def purge(self, user_id: uuid.UUID) -> int:
        """Deletes every track of a user.

        Returns:
            The number of deleted tracks.
        """
        ...
