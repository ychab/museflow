import uuid
from abc import ABC
from abc import abstractmethod

from museflow.application.outputs.playlist import PlaylistQualitySummary
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.playlist import PlaylistVerdict
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistQualityGroupBy
from museflow.domain.enums import PlaylistType


class PlaylistRepository(ABC):
    @abstractmethod
    async def create(self, playlist: Playlist) -> Playlist: ...

    @abstractmethod
    async def get_list(
        self,
        user_id: uuid.UUID,
        type: PlaylistType | None = None,
        provider: MusicProvider | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Playlist]:
        """Return playlists for the user, of the given type and provider if any, ordered by creation date descending.

        tracks=[] in all results. `limit` and `offset` page them; no limit returns them all.
        """
        ...

    @abstractmethod
    async def count(
        self,
        user_id: uuid.UUID,
        type: PlaylistType | None = None,
        provider: MusicProvider | None = None,
    ) -> int:
        """Return how many playlists `get_list` finds with the same filters, all pages together."""
        ...

    @abstractmethod
    async def get(self, user_id: uuid.UUID, playlist_id: uuid.UUID) -> Playlist | None:
        """Return a single playlist with its tracks, or None if not found."""
        ...

    @abstractmethod
    async def get_by_job_id(self, user_id: uuid.UUID, job_id: uuid.UUID) -> Playlist | None:
        """Return the playlist the job created, with its tracks, or None if it created none."""
        ...

    @abstractmethod
    async def get_user_track_ids(self, user_id: uuid.UUID, type: PlaylistType) -> frozenset[uuid.UUID]:
        """Return the distinct IDs of the user's tracks across all of their playlists of the given type."""
        ...

    @abstractmethod
    async def delete(self, user_id: uuid.UUID, playlist_id: uuid.UUID) -> bool:
        """Delete a single playlist. Returns True if found and deleted, False otherwise.

        Its verdict stays, with the ratings its tracks have by then.
        """
        ...

    @abstractmethod
    async def purge(
        self,
        user_id: uuid.UUID,
        type: PlaylistType | None = None,
        provider: MusicProvider | None = None,
    ) -> int:
        """Delete playlists matching the given filters. Returns the number of playlists deleted.

        Their verdicts stay, as with `delete`.
        """
        ...

    @abstractmethod
    async def upsert_verdict(self, verdict: PlaylistVerdict) -> None:
        """Save the verdict on the playlist, replacing the former one if any."""
        ...

    @abstractmethod
    async def delete_verdict(self, user_id: uuid.UUID, playlist_id: uuid.UUID) -> None:
        """Delete the verdict on the playlist; without one, do nothing."""
        ...

    @abstractmethod
    async def get_quality(
        self,
        user_id: uuid.UUID | None,
        group_by: list[PlaylistQualityGroupBy],
    ) -> PlaylistQualitySummary:
        """Sum the verdicts and the ratings of the generated playlists per group, sorted by the groups' values.

        A deleted playlist still counts when it had a verdict.

        Args:
            user_id: The user whose playlists are summed, or None for every user's.
            group_by: The groupings of the rows, one value per grouping in each group.
        """
        ...
