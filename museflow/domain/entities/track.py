import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime

from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.domain.types import LocaleCode
from museflow.domain.utils.text import generate_fingerprint


@dataclass(frozen=True, kw_only=True)
class ProviderLink:
    provider: MusicProvider
    provider_id: str


@dataclass(frozen=True, kw_only=True)
class Track:
    """A song, whoever listens to it: what a user did with it is in their `UserTrack`."""

    id: uuid.UUID = field(default_factory=uuid.uuid4)

    name: str
    artists: list[str] = field(default_factory=list)
    album_name: str | None = None
    # Read-only: the album's release year, as the provider catalogue returns it; never saved with the track.
    album_year: int | None = None

    fingerprint: str = ""

    provider_links: list[ProviderLink] = field(default_factory=list)

    genres: list[GenreTag] = field(default_factory=list)
    moods: list[MoodTag] = field(default_factory=list)
    locales: list[LocaleCode] | None = None

    @property
    def primary_artist(self) -> str:
        return self.artists[0]

    def get_provider_id(self, provider: MusicProvider) -> str | None:
        return next((link.provider_id for link in self.provider_links if link.provider == provider), None)

    def __str__(self) -> str:
        return f"{', '.join(self.artists)} - {self.name}"

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("Track.name must not be empty")
        if not self.provider_links:
            raise ValueError("Track must have at least one provider link")
        if not self.artists:
            raise ValueError("Track must have at least one artist")

        if not self.fingerprint:
            fingerprint_val = generate_fingerprint(
                name=self.name,
                artist_names=[self.primary_artist],
            )
            object.__setattr__(self, "fingerprint", fingerprint_val)


@dataclass(frozen=True, kw_only=True)
class UserTrack:
    """A track in a user's library: where it comes from, and what the user did with it."""

    id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_id: uuid.UUID
    track: Track

    source: TrackSource = TrackSource.HISTORY
    score: int | None = None
    rating_skipped: bool = False

    # Read-only: computed from the user's plays (`TrackPlay`) when loaded, never saved with the track.
    # A track is written without them; its plays are saved on their own.
    played_at_first: datetime | None = None
    played_at_last: datetime | None = None
    played_count: int = 0

    def __str__(self) -> str:
        return str(self.track)

    def __post_init__(self) -> None:
        # A constant, not a setting: a new scale changes it along with a migration of the saved ratings, and a
        # missed migration fails here rather than skewing the stats.
        if self.score is not None and not TRACK_SCORE_MIN <= self.score <= TRACK_SCORE_MAX:
            raise ValueError(f"UserTrack.score must be between {TRACK_SCORE_MIN} and {TRACK_SCORE_MAX}")
