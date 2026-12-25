import uuid
from abc import ABC
from abc import abstractmethod

from museflow.domain.enums import MusicProvider
from museflow.domain.value_objects.job import JobProgress
from museflow.domain.value_objects.track import AlbumCover


class AlbumCoverCachePort(ABC):
    """The album covers of the tracks, kept for a while: the provider's terms allow only a temporary copy."""

    @abstractmethod
    async def get_many(self, provider: MusicProvider, provider_ids: list[str]) -> dict[str, AlbumCover | None]:
        """Returns the covers kept for these tracks, by their ID at the provider.

        Returns:
            None for a track kept without a cover; a track not kept, or no longer, is left out.

        Raises:
            CacheUnavailableError: If the cache cannot answer.
        """

    @abstractmethod
    async def set_many(self, provider: MusicProvider, covers: dict[str, AlbumCover | None]) -> None:
        """Keeps the covers, None for a track without one, until they expire.

        Raises:
            CacheUnavailableError: If the cache cannot answer.
        """


class JobProgressCachePort(ABC):
    """The step each running job is at, kept for its client: nothing depends on it, losing it loses no work."""

    @abstractmethod
    async def get_many(self, job_ids: list[uuid.UUID]) -> dict[uuid.UUID, JobProgress]:
        """Returns the progress kept for these jobs; a job without one is left out.

        Raises:
            CacheUnavailableError: If the cache cannot answer.
        """

    @abstractmethod
    async def set(self, job_id: uuid.UUID, progress: JobProgress) -> None:
        """Keeps the progress of a job, in place of the one before, until it expires.

        Raises:
            CacheUnavailableError: If the cache cannot answer.
        """

    @abstractmethod
    async def delete(self, job_id: uuid.UUID) -> None:
        """Forgets the progress of a job, if any.

        Raises:
            CacheUnavailableError: If the cache cannot answer.
        """
