import uuid
from dataclasses import dataclass
from datetime import datetime

from museflow.domain.const import TRACK_REJECTION_MIN_DAYS
from museflow.domain.const import TRACK_REJECTION_MIN_SKIPS
from museflow.domain.entities.track import Track
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.types import LocaleCode


@dataclass(frozen=True, kw_only=True)
class AlbumCover:
    """The cover of a track's album, as URLs on the provider's servers, which serve the images."""

    small: str  # for a thumbnail: the smallest at least `ALBUM_COVER_SMALL_MIN_WIDTH` wide, or else the widest
    large: str  # the widest


@dataclass(frozen=True, kw_only=True)
class TrackKnownIdentifiers:
    """The tracks a user already knows."""

    fingerprints: frozenset[str]

    def is_known(self, track: Track) -> bool:
        return track.fingerprint in self.fingerprints


@dataclass(frozen=True, kw_only=True)
class TrackPlay:
    """One listen of a track by a user."""

    user_track_id: uuid.UUID
    played_at: datetime


@dataclass(frozen=True, kw_only=True)
class TrackSkip:
    """A listen the user cut short on purpose: a hint they may not like the track, never a certainty."""

    user_id: uuid.UUID
    track_id: uuid.UUID
    skipped_at: datetime


@dataclass(frozen=True, kw_only=True)
class TrackRejectionRule:
    """When the skips of a track the user never played say they probably dislike it."""

    min_skips: int = TRACK_REJECTION_MIN_SKIPS
    min_days: int = TRACK_REJECTION_MIN_DAYS


@dataclass(frozen=True, kw_only=True)
class TrackRejection:
    """A track the user probably dislikes, by the rule: how often they skipped it, over how many distinct days."""

    track: Track
    skips: int
    days: int


@dataclass(frozen=True, kw_only=True)
class TrackEnrichment:
    track_id: uuid.UUID
    genres: list[GenreTag]
    moods: list[MoodTag]
    locales: list[LocaleCode] | None = None
