import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime

from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType


@dataclass(frozen=True, kw_only=True)
class Playlist:
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_id: uuid.UUID

    name: str
    provider: MusicProvider = MusicProvider.SPOTIFY
    provider_id: str

    type: PlaylistType
    snapshot_id: str | None = None
    tracks: list[UserTrack] = field(default_factory=list)

    # Advisor playlists only (discovery, explore) — nullable, populated by the use case that creates them.
    profile_id: uuid.UUID | None = None
    profile_name: str | None = None  # read with the profile, never stored on the playlist
    reasoning: str | None = None
    prompt: str | None = None
    focus: DiscoveryFocus | None = None

    job_id: uuid.UUID | None = None  # the job that created it: a retry of the job finds it, creates no other

    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
