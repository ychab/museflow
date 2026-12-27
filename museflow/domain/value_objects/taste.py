from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from typing import TypedDict

from museflow.domain.entities.track import Track
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import GenreTag


class TechnicalFingerprint(TypedDict):
    energy: float
    acousticness: float
    rhythmic_complexity: float
    atmospheric: float
    instrumentalness: float


class TasteEra(TypedDict):
    era_label: str  # AI-generated name, e.g. "The Post-Rock Exploration"
    started_on: str  # ISO date, as the profile is stored as JSON
    ended_on: str  # same
    technical_fingerprint: TechnicalFingerprint
    dominant_moods: list[str]
    periods: int  # the listening periods the era spans, counted by the code


class TasteProfileData(TypedDict):
    taste_timeline: list[TasteEra]  # chronological, the oldest era first
    core_identity: dict[str, float]  # stable DNA, e.g. {"progressive metal": 0.8}
    current_vibe: dict[str, float]  # the latest period's tags

    # Populated by final psychographic reflection only
    personality_archetype: str | None
    life_phase_insights: list[str]

    # Populated by final psychographic reflection only
    musical_identity_summary: str | None  # 2-3 sentence narrative of the listener's evolution
    behavioral_traits: dict[str, float]  # e.g. {"openness": 0.9, "rhythmic_dependency": 0.7}
    discovery_style: str | None  # e.g. "The Digger" or "The Loyalist"


@dataclass(frozen=True, kw_only=True)
class ArtistSuggested:
    name: str
    sound: str  # what the advisor wants from this artist for the request, to guide the pick among their tracks
    score: float
    # The request asks for this artist's own tracks ("tracks of X I don't know"), not for their sound: their search
    # goes deeper and their tracks are not capped per artist.
    requested: bool = False


@dataclass(frozen=True, kw_only=True)
class DiscoveryArtistStrategy:
    reasoning: str
    strategy_label: str
    artists: list[ArtistSuggested]
    suggested_playlist_name: str


@dataclass(frozen=True, kw_only=True)
class ArtistSearch:
    """What the catalogue search of one artist gave: its tracks the user does not know are offered to the advisor."""

    artist: str
    found: int = 0  # catalogue tracks the search returned
    matched: int = 0  # among them, those crediting the artist
    tracks: list[Track] = field(default_factory=list)  # among those, the tracks the user does not know
    rejected: bool = False  # the provider refused the search query


@dataclass(frozen=True, kw_only=True)
class TrackPicked:
    """A catalogue track the advisor chose among the candidates it was given."""

    track: Track
    score: float
    genre: GenreTag  # its macro genre, by the advisor: the playlist's colour, never written to the catalogue


@dataclass(frozen=True, kw_only=True)
class ExplorationPicks:
    """What the advisor chose in one round of an exploration, and the name it suggests for the playlist so far."""

    tracks: list[TrackPicked]
    suggested_playlist_name: str


@dataclass(frozen=True, kw_only=True)
class PeriodTrack:
    """A track as listened to during one period."""

    user_track: UserTrack
    plays: int  # in the period, not over the whole history


@dataclass(frozen=True, kw_only=True)
class ListeningPeriod:
    """A slice of the listening history, from its first to its last play, with the tracks played in it.

    Most played first; past a bound, only the most played: `seeded_plays` then counts fewer plays than `plays`.
    """

    start: datetime
    end: datetime
    plays: int  # every play of the period, not only those of its tracks
    tracks: list[PeriodTrack]

    @property
    def seeded_plays(self) -> int:
        return sum(track.plays for track in self.tracks)


@dataclass(frozen=True, kw_only=True)
class TasteProfileCheckpoint:
    """Where a paused build of a profile resumes: the profile merged so far, after its first `batch_index` periods.

    The periods are those its first try cut, as they were then: a resume reads them back instead of cutting the history
    again, which an import or a rating since would cut otherwise, mixing two cuts in one profile.
    """

    profile: TasteProfileData
    batch_index: int
    periods: list[ListeningPeriod]
