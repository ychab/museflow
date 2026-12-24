from museflow.application.ports.providers.catalog import ProviderCatalogPort


async def get_playback_duration(provider_id: str, catalog: ProviderCatalogPort) -> int:
    """How long the playback of the track lasts at the provider, in milliseconds."""
    return await catalog.get_track_duration_ms(provider_id)
