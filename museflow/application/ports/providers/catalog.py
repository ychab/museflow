from abc import ABC
from abc import abstractmethod

from museflow.domain.value_objects.track import AlbumCover


class ProviderCatalogPort(ABC):
    """The public catalogue of a music provider, read with the application's own credentials: no user needed."""

    @abstractmethod
    async def get_album_covers(self, provider_ids: list[str]) -> dict[str, AlbumCover | None]:
        """Returns the album cover of each track, by its ID at the provider.

        Returns:
            Every ID asked: None for a track without a cover, or one the provider doesn't know.

        Raises:
            ProviderRateLimitExceededError: If the provider's rate limit holds the call too long.
            ProviderRequestError: If the provider refuses or fails the call, or answers too late.
        """
        ...

    @abstractmethod
    async def get_track_duration_ms(self, provider_id: str) -> int:
        """Returns how long the track lasts.

        Raises:
            ProviderRateLimitExceededError: If the provider's rate limit holds the call too long.
            ProviderRequestError: If the provider refuses or fails the call, doesn't know the track, or answers too
                late.
        """
        ...
