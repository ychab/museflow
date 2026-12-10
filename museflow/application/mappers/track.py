import uuid

from museflow.application.inputs.track import ProviderLinkEntryInput
from museflow.application.inputs.track import TrackEntryInput
from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import Track


def to_track(entry: TrackEntryInput, user_id: uuid.UUID) -> Track:
    return Track(
        user_id=user_id,
        name=entry.name,
        artists=entry.artists,
        album_name=entry.album_name,
        fingerprint=entry.fingerprint,
        provider_links=[
            ProviderLink(provider=link.provider, provider_id=link.provider_id) for link in entry.provider_links
        ],
        source=entry.source,
    )


def to_track_entry(track: Track) -> TrackEntryInput:
    return TrackEntryInput(
        fingerprint=track.fingerprint,
        name=track.name,
        artists=track.artists,
        album_name=track.album_name,
        source=track.source,
        provider_links=[
            ProviderLinkEntryInput(provider=link.provider, provider_id=link.provider_id)
            for link in track.provider_links
        ],
    )
