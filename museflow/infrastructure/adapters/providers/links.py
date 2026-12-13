from museflow.domain.enums import MusicProvider
from museflow.infrastructure.adapters.providers.spotify import links as spotify_links


def build_track_url(provider: MusicProvider, provider_id: str) -> str:
    """The track's page at the provider, which a client opens without knowing the provider's URL scheme."""
    match provider:
        case MusicProvider.SPOTIFY:
            return spotify_links.build_track_url(provider_id)
        case _:
            raise ValueError(f"Unknown provider: {provider}")


def build_playlist_url(provider: MusicProvider, provider_id: str) -> str:
    """The playlist's page at the provider, which a client opens without knowing the provider's URL scheme."""
    match provider:
        case MusicProvider.SPOTIFY:
            return spotify_links.build_playlist_url(provider_id)
        case _:
            raise ValueError(f"Unknown provider: {provider}")
