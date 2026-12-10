import uuid

from museflow.application.inputs.track import ProviderLinkEntryInput
from museflow.application.inputs.track import TrackEntryInput
from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import Track
from museflow.domain.entities.track import UserTrack


def to_user_track(entry: TrackEntryInput, user_id: uuid.UUID) -> UserTrack:
    track = Track(
        user_id=user_id,
        name=entry.name,
        artists=entry.artists,
        album_name=entry.album_name,
        fingerprint=entry.fingerprint,
        provider_links=[
            ProviderLink(provider=link.provider, provider_id=link.provider_id) for link in entry.provider_links
        ],
    )
    return UserTrack(user_id=user_id, track=track, source=entry.source)


def to_track_entry(user_track: UserTrack) -> TrackEntryInput:
    track = user_track.track
    return TrackEntryInput(
        fingerprint=track.fingerprint,
        name=track.name,
        artists=track.artists,
        album_name=track.album_name,
        source=user_track.source,
        provider_links=[
            ProviderLinkEntryInput(provider=link.provider, provider_id=link.provider_id)
            for link in track.provider_links
        ],
    )
