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
    """A repository for managing `Track` entities."""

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
        """Retrieves a list of tracks for a specific user.

        Args:
            user_id: The ID of the user whose tracks are to be retrieved.
            provider: A provider to filter on.
            order: Ordered list of (column, direction) tuples. Defaults to [(CREATED_AT, ASC)].
                   Use RANDOM as the sole entry for random ordering. Nullable columns
                   always sort NULLs last regardless of direction. Ignored when min_score is set
                   and order is not explicitly provided (falls back to score descending).
            offset: The number of tracks to skip before starting to collect the result set.
            limit: The maximum number of tracks to return.
            min_score: When set, only tracks with score >= min_score are returned. If order is
                       not explicitly provided, results are ordered by score descending so the
                       highest-rated tracks come first when limit is applied.
            max_score: When set, only tracks with score <= max_score are returned.
            source: When set, only tracks whose source bit includes this flag are returned.
            unrated_only: When True, only tracks with no score are returned.
            exclude_skipped: When True, tracks whose score_skipped is True are omitted.
            score_skipped_only: When True, only tracks whose score_skipped is True are returned.
            artist_name: When set, only tracks whose primary artist (first in the artists list)
                         matches this name (case-insensitive) are returned.
            played_first_min: When set, only tracks first played on or after this date are returned.
            played_first_max: When set, only tracks first played on or before this date are returned.
            played_last_min: When set, only tracks last played on or after this date are returned.
            played_last_max: When set, only tracks last played on or before this date are returned.
            exclude_ids: When set, tracks whose id is in this list are excluded.
            fingerprints: When set, only tracks whose fingerprint is in this list are returned (none when empty).
            titles: When set, only tracks whose normalized title (the fingerprint's part before `|`) is in this list
                    are returned (none when empty), whatever their artists.
            missing_fields: When set, only tracks missing at least one of the given enrichment fields are returned.
            genres: When set, only tracks whose genres array overlaps (OR) with any listed tag are returned.
            moods: When set, only tracks whose moods array overlaps (OR) with any listed tag are returned.
            locales: When set, only tracks whose locales array overlaps (OR) with any listed code are returned.

        Returns:
            A list of `Track` entities.
        """
        ...

    @abstractmethod
    async def search(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider | None = None,
        artist: str | None = None,
        name: str | None = None,
        source: TrackSource | None = None,
        after: TrackPageKey | None = None,
        limit: int | None = None,
    ) -> list[Track]:
        """Searches a user's tracks, sorted by name then ID.

        Args:
            provider: When set, only the tracks linked to this provider.
            artist: When set, only the tracks whose primary artist contains it, ignoring case.
            name: When set, only the tracks whose name contains it, ignoring case.
            source: When set, only the tracks whose source includes this flag.
            after: When set, only the tracks sorted after this key: the page that follows it.
            limit: The most tracks to return; all of them when None.
        """
        ...

    @abstractmethod
    async def get_known_identifiers(self, user_id: uuid.UUID, fingerprints: list[str]) -> TrackKnownIdentifiers:
        """
        Queries the database to find which of the provided fingerprints are already owned by the user.

        Args:
            user_id: The ID of the user whose known tracks are to be retrieved.
            fingerprints: A list of fingerprints to filter on.

        Returns:
            A value object TrackKnownIdentifiers containing the known fingerprints.
        """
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
        """Performs a bulk "upsert" (insert or update) of track records.

        This method efficiently handles large batches of tracks, inserting new ones
        and updating existing ones based on a unique constraint (e.g., user ID + provider ID).

        Args:
            tracks: A list of `Track` entities to upsert.
            batch_size: The number of records to process in each batch.

        Returns:
            A tuple containing the row ID of each upserted track keyed by fingerprint (the existing row's ID on
            conflict), and the total number of created rows.

        Note:
            Some fields might be intentionally excluded from the ON CONFLICT DO UPDATE clause
            to protect enrichment data and user decisions from being overwritten by re-imports.
            Use :meth:`bulk_update` to write those fields explicitly.
        """
        ...

    @abstractmethod
    async def bulk_update(self, tracks: list[Track], fields: frozenset[EnrichField]) -> None:
        """Updates specific enrichment fields for a batch of existing tracks.

        Args:
            tracks: Track entities carrying the new field values (identified by ``id``).
            fields: Enrichment fields to write. Only these fields are updated; all others are left untouched.
        """
        ...

    @abstractmethod
    async def rate(self, user_id: uuid.UUID, track_id: uuid.UUID, score: int) -> None:
        """Persist a user rating on a track.

        Raises:
            TrackNotFoundError: If the track is not found for this user.
        """
        ...

    @abstractmethod
    async def skip(self, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        """Permanently mark a track as unrateable.

        Sets score_skipped = True so the track is excluded from future rating queues.

        Raises:
            TrackNotFoundError: If the track is not found for this user.
        """
        ...

    @abstractmethod
    async def reset_score(self, user_id: uuid.UUID, source: TrackSource) -> int:
        """Reset scores to NULL for all tracks matching the source bit.

        Args:
            user_id: Scopes the reset to this user.
            source: Tracks whose source includes this bit will have their score cleared.

        Returns:
            The number of tracks whose score was reset.
        """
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
            user_id: Scopes the change to this user.
            provider: The provider whose link to remove.
            track_ids: When set, only these tracks are unlinked; otherwise all the user's tracks are.

        Returns:
            The ids of the unlinked tracks left with no provider link, for the caller to delete.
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
