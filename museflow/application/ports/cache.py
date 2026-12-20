from abc import ABC
from abc import abstractmethod

from museflow.domain.enums import MusicProvider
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
