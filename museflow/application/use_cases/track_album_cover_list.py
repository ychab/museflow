import logging

from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.providers.catalog import ProviderCatalogPort
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import CacheUnavailableError
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.value_objects.track import AlbumCover

logger = logging.getLogger(__name__)


async def get_album_covers(
    provider: MusicProvider,
    provider_ids: list[str],
    cache: AlbumCoverCachePort,
    catalog: ProviderCatalogPort,
) -> dict[str, AlbumCover | None]:
    """The album covers of the tracks, from the cache, else from the provider, then kept in the cache.

    A cover is never worth failing the caller: a cache or a provider that cannot answer only leaves covers out.

    Returns:
        By the track's ID at the provider: None for a track without a cover or unknown to it; one not reached is left
        out.
    """
    try:
        covers = await cache.get_many(provider, provider_ids)
    except CacheUnavailableError:
        logger.warning(f"Album cover cache unavailable, asking {provider} for every cover", exc_info=True)
        covers = {}

    missing = [provider_id for provider_id in dict.fromkeys(provider_ids) if provider_id not in covers]
    if not missing:
        return covers

    try:
        fetched = await catalog.get_album_covers(missing)
    except ProviderRateLimitExceededError, ProviderRequestError:
        logger.warning(f"{provider} gave no album covers, {len(missing)} left out", extra={"missing": len(missing)})
        return covers

    if fetched:
        try:
            await cache.set_many(provider, fetched)
        except CacheUnavailableError:
            logger.warning(f"Album cover cache unavailable, {len(fetched)} covers not kept", exc_info=True)

    return covers | fetched
