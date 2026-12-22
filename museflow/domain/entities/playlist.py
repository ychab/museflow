import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime

from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import Verdict
from museflow.domain.enums import VerdictReason


@dataclass(frozen=True, kw_only=True)
class Playlist:
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_id: uuid.UUID

    title: str
    provider: MusicProvider = MusicProvider.SPOTIFY
    provider_id: str

    type: PlaylistType
    snapshot_id: str | None = None
    tracks: list[UserTrack] = field(default_factory=list)
    # The macro genre most of its tracks share, set once at its creation; None when none of them had one
    dominant_genre: GenreTag | None = None

    # Advisor playlists only (discovery, explore) — nullable, populated by the use case that creates them.
    profile_id: uuid.UUID | None = None
    profile_name: str | None = None  # read with the profile, never stored on the playlist
    reasoning: str | None = None
    prompt: str | None = None
    focus: DiscoveryFocus | None = None

    job_id: uuid.UUID | None = None  # the job that created it: a retry of the job finds it, creates no other

    # Read with the playlist, never stored on it: the verdict outlives it
    verdict: Verdict | None = None
    verdict_reason: VerdictReason | None = None
    # The provider's ID of its first track, whose album cover shows it; None when it is empty or that track has no link
    cover_provider_id: str | None = None

    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __str__(self) -> str:
        return self.title


@dataclass(frozen=True, kw_only=True)
class PlaylistVerdict:
    """The user's verdict on a generated playlist, with what tells how it was made once the playlist is deleted."""

    id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_id: uuid.UUID
    playlist_id: uuid.UUID

    verdict: Verdict
    reason: VerdictReason | None = None

    type: PlaylistType
    focus: DiscoveryFocus | None = None
    run_id: uuid.UUID | None = None  # the LLM usage of the run, so its models; None when none was saved

    def __post_init__(self) -> None:
        if self.reason is not None and self.verdict != Verdict.DOWN:
            raise ValueError("Only a verdict down takes a reason")
