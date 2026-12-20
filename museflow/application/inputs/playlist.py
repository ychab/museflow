import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import date
from typing import Annotated
from typing import Final
from typing import Self

from pydantic import AwareDatetime
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import field_validator
from pydantic import model_validator

from museflow.application.inputs.track import TrackEntryInput
from museflow.application.inputs.track import TrackNameFilter
from museflow.application.types import Cleaned
from museflow.domain.const import DISCOVERY_PROMPT_MAX_LENGTH
from museflow.domain.const import GENRE_MACRO_TAGS
from museflow.domain.const import HISTORY_PLAYLIST_LIMIT_MAX
from museflow.domain.const import HISTORY_PLAYLIST_LOCALES_MAX
from museflow.domain.const import PLAYLIST_TITLE_MAX_LENGTH
from museflow.domain.const import PROVIDER_ID_MAX_LENGTH
from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistHistoryOrderBy
from museflow.domain.enums import PlaylistType
from museflow.domain.types import LocaleCode

# Far above the bound of a new request, which older ones did not have: an imported prompt is never sent to an advisor
IMPORTED_PROMPT_MAX_LENGTH: Final[int] = 10_000

PlaylistTitle = Annotated[str, Field(min_length=1, max_length=PLAYLIST_TITLE_MAX_LENGTH), Cleaned]
PlaylistPrompt = Annotated[str, Field(min_length=1, max_length=DISCOVERY_PROMPT_MAX_LENGTH), Cleaned]

# A `type` statement: a schema generated from the inputs names a locale after it, not after its pattern
type LocaleCodeInput = Annotated[LocaleCode, Field(pattern=r"^[a-z]{2}$")]


@dataclass(frozen=True, kw_only=True)
class CreateHistoryPlaylistConfigInput:
    title: str | None = None
    score_min: int | None = None
    score_max: int | None = None
    artist_name: str | None = None
    genres: list[GenreTag] = field(default_factory=list)
    moods: list[MoodTag] = field(default_factory=list)
    locales: list[LocaleCode] = field(default_factory=list)
    played_first_min: date | None = None
    played_first_max: date | None = None
    played_last_min: date | None = None
    played_last_max: date | None = None
    allow_duplicate: bool = False
    group_by_artists: bool = False
    dry_run: bool = False
    sort_by: PlaylistHistoryOrderBy = PlaylistHistoryOrderBy.PLAYED_COUNT
    limit: int = 20
    # The job creating the playlist, saved with it: a retry of the job finds it instead of creating another
    job_id: uuid.UUID | None = None


class CreateHistoryPlaylistJobInput(BaseModel):
    """What a history playlist job runs on, kept as its input: the filters and the order of the history tracks.

    A Pydantic model: the API validates it as the request body, the job keeps it as JSON, read back with
    `model_validate`. No dry run: its outcome is a list of tracks, not a playlist a job can return.
    """

    model_config = ConfigDict(frozen=True)

    provider: MusicProvider = Field(
        default=MusicProvider.SPOTIFY, description="The music provider holding the playlist"
    )
    title: PlaylistTitle | None = Field(default=None, description="The playlist title. Default: `History`")
    score_min: int | None = Field(default=None, ge=TRACK_SCORE_MIN, le=TRACK_SCORE_MAX)
    score_max: int | None = Field(default=None, ge=TRACK_SCORE_MIN, le=TRACK_SCORE_MAX)
    artist_name: TrackNameFilter | None = Field(default=None, description="The primary artist of the tracks")
    genres: list[GenreTag] = Field(
        default_factory=list, max_length=len(GenreTag), description="Tracks of any of these genres"
    )
    moods: list[MoodTag] = Field(
        default_factory=list, max_length=len(MoodTag), description="Tracks of any of these moods"
    )
    locales: list[LocaleCodeInput] = Field(
        default_factory=list,
        max_length=HISTORY_PLAYLIST_LOCALES_MAX,
        description="Tracks sung in any of these languages, ISO 639-1 codes",
    )
    played_first_min: date | None = Field(default=None, description="Tracks first played on or after this day")
    played_first_max: date | None = Field(default=None, description="Tracks first played on or before this day")
    played_last_min: date | None = Field(default=None, description="Tracks last played on or after this day")
    played_last_max: date | None = Field(default=None, description="Tracks last played on or before this day")
    allow_duplicate: bool = Field(default=False, description="Keep the tracks of the previous history playlists")
    group_by_artists: bool = Field(default=False, description="Group the tracks by primary artist")
    sort_by: PlaylistHistoryOrderBy = Field(default=CreateHistoryPlaylistConfigInput.sort_by)
    limit: int = Field(default=CreateHistoryPlaylistConfigInput.limit, ge=1, le=HISTORY_PLAYLIST_LIMIT_MAX)

    @model_validator(mode="after")
    def _check_ranges(self) -> Self:
        ranges = (
            ("score", self.score_min, self.score_max),
            ("played_first", self.played_first_min, self.played_first_max),
            ("played_last", self.played_last_min, self.played_last_max),
        )
        for name, low, high in ranges:
            if low is not None and high is not None and low > high:  # type: ignore[operator]
                raise ValueError(f"{name}_min cannot be after {name}_max")
        return self


class PlaylistEntryInput(BaseModel):
    """One exported playlist, its tracks in order.

    The provider's ID identifies it, and the profile travels by name, as our own IDs change across databases. The job
    link is dropped, as jobs are not exported.
    """

    provider: MusicProvider
    provider_id: str = Field(max_length=PROVIDER_ID_MAX_LENGTH)
    snapshot_id: str | None = Field(default=None, max_length=PROVIDER_ID_MAX_LENGTH)
    type: PlaylistType
    title: PlaylistTitle
    dominant_genre: GenreTag | None = None
    profile_name: str | None = None
    # Unbounded, as in the database: the advisor wrote it, at any length, and its export must read back
    reasoning: str | None = None
    prompt: str | None = Field(default=None, max_length=IMPORTED_PROMPT_MAX_LENGTH)
    focus: DiscoveryFocus | None = None
    created_at: AwareDatetime
    tracks: list[TrackEntryInput]

    @field_validator("dominant_genre")
    @classmethod
    def _check_macro(cls, genre: GenreTag | None) -> GenreTag | None:
        if genre is not None and genre not in GENRE_MACRO_TAGS:
            raise ValueError(f"Not a macro genre: {genre}")
        return genre
