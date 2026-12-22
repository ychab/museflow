from dataclasses import dataclass
from dataclasses import field

from museflow.domain.entities.track import Track
from museflow.domain.value_objects.track import AlbumCover


@dataclass(frozen=True, kw_only=True)
class TracksFound:
    """What a catalogue search gave: the tracks, and the album covers its answers already carried."""

    tracks: list[Track] = field(default_factory=list)
    # By the track's ID at the provider: None for an album without images
    covers: dict[str, AlbumCover | None] = field(default_factory=dict)
