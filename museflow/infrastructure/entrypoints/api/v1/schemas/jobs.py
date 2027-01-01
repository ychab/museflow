import uuid
from datetime import date
from datetime import datetime
from typing import Annotated
from typing import Final
from typing import Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import TypeAdapter
from pydantic import computed_field

from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import GenreTag
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistHistoryOrderBy
from museflow.domain.enums import ProgressStep

# What the user can do about each failure: a client shows it, or its own text for the code
_JOB_ERROR_MESSAGES: Final[dict[JobErrorCode, str]] = {
    JobErrorCode.USER_NOT_FOUND: "The account was deleted",
    JobErrorCode.LLM_BUDGET_EXCEEDED: (
        "The LLM budget of the period is spent: post the job again from retry_at, a taste build resumes "
        "where it stopped"
    ),
    JobErrorCode.RATE_LIMITED: "A service refused too many calls: post the job again in a few minutes",
    JobErrorCode.PROVIDER_NOT_CONNECTED: "The music provider is not connected: connect it, then post the job again",
    JobErrorCode.ARCHIVE_INVALID: "The archive can't be read, or is too large: upload another export",
    JobErrorCode.HISTORY_FILES_NOT_FOUND: (
        "The archive holds no streaming history file: upload the extended streaming history export"
    ),
    JobErrorCode.HISTORY_INVALID_FORMAT: "A streaming history file is not in the provider's format",
    JobErrorCode.TASTE_BUILD_PAUSED: "The build stopped: post the job again later, it resumes where it stopped",
    JobErrorCode.TASTE_BUILD_FAILED: "The profile could not be built from the answer of the LLM: post the job again",
    JobErrorCode.TASTE_BUILD_IN_PROGRESS: "Another build of this profile runs: wait for it to end",
    JobErrorCode.TASTE_PROFILE_NOT_FOUND: "The taste profile was not found: it may have been deleted",
    JobErrorCode.TASTE_PROFILE_NOT_READY: "The taste profile is not built yet: build it first",
    JobErrorCode.TASTE_PROFILE_RATED_ONLY_MISMATCH: (
        "The build under way uses the other track scope: post it again with the same rated-only choice"
    ),
    JobErrorCode.TASTE_NO_SEED: "No track to build the profile from: import a streaming history first",
    JobErrorCode.DISCOVERY_NO_NEW_TRACKS: "Every track found is already known: try another prompt or focus",
    JobErrorCode.DISCOVERY_STRATEGY_FAILED: "No search could be drawn from the request: try another prompt",
    JobErrorCode.PLAYLIST_NO_TRACKS: "No track matches the filters: widen them",
    JobErrorCode.STALLED: "The job stopped answering: post it again",
    JobErrorCode.UNAVAILABLE: "A service stayed unreachable: post the job again later",
    JobErrorCode.UNEXPECTED: "An unexpected error occurred",
}


class TrackHistoryImportJobInputResponse(BaseModel):
    """The options of the import; where its files are stays internal."""

    provider: MusicProvider
    min_ms_played: int
    purge: bool


class TrackHistoryImportJobResultResponse(BaseModel):
    """The report of the import. A job resumed after its worker died counts the plays created by its last try only."""

    items_read: int
    items_skipped_no_timestamp: int
    items_skipped_short_play: int
    items_skipped_no_track_id: int
    unique_track_ids: int
    tracks_already_known: int
    plays_total: int
    plays_created: int
    skips_total: int
    skips_created: int
    tracks_created: int
    tracks_purged: int


class TasteBuildJobInputResponse(BaseModel):
    name: str
    title: str
    rated_only: bool


class TasteBuildJobResultResponse(BaseModel):
    """The profile built: read it by its name."""

    name: str
    tracks_count: int = Field(description="The tracks the profile was built from")


class PlaylistDiscoveryCreateJobInputResponse(BaseModel):
    provider: MusicProvider
    prompt: str | None
    focus: DiscoveryFocus | None
    profile_name: str = Field(description="The taste profile guiding the advisor, the default one when none was asked")
    title: str | None
    playlist_limit: int


class PlaylistExplorationCreateJobInputResponse(BaseModel):
    provider: MusicProvider
    prompt: str | None
    title: str | None
    playlist_limit: int


class PlaylistHistoryCreateJobInputResponse(BaseModel):
    provider: MusicProvider
    title: str | None
    score_min: int | None
    score_max: int | None
    artist_name: str | None
    genres: list[GenreTag]
    moods: list[MoodTag]
    locales: list[str]
    played_first_min: date | None
    played_first_max: date | None
    played_last_min: date | None
    played_last_max: date | None
    allow_duplicate: bool
    group_by_artists: bool
    sort_by: PlaylistHistoryOrderBy
    limit: int


class PlaylistCreateJobResultResponse(BaseModel):
    """The playlist created: read it by its ID."""

    playlist_id: uuid.UUID
    title: str
    tracks_count: int = Field(description="The tracks of the playlist, fewer than asked when too few were found")


class JobErrorResponse(BaseModel):
    """Why the job failed: the code to switch on, what the user can do, and from when posting it again may succeed."""

    model_config = ConfigDict(from_attributes=True)

    code: JobErrorCode
    retry_at: datetime | None = Field(description="From when posting the job again may succeed, when known")

    @computed_field
    def message(self) -> str:
        return _JOB_ERROR_MESSAGES[self.code]


class JobProgressResponse(BaseModel):
    """The step a running job is at, for the client to word in its own language."""

    model_config = ConfigDict(from_attributes=True)

    step: ProgressStep
    attempt: int | None = Field(description="Which attempt runs the step, in a flow that may take several")
    done: int | None = Field(description="The units of the step gone through, for a step with a count")
    total: int | None = Field(description="The units the step goes through, for a step with a count")


class BaseJobResponse(BaseModel):
    """What every kind of job answers; each kind adds its `kind`, `input` and `result`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: JobStatus
    error: JobErrorResponse | None = Field(description="Why the job failed, once failed")
    progress: JobProgressResponse | None = Field(
        description="The step a running job is at; null when unknown, or when its kind tells none"
    )
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class TrackHistoryImportJobResponse(BaseJobResponse):
    kind: Literal[JobKind.TRACK_HISTORY_IMPORT]
    input: TrackHistoryImportJobInputResponse
    result: TrackHistoryImportJobResultResponse | None = Field(description="What the job returned, once done")


class TasteBuildJobResponse(BaseJobResponse):
    kind: Literal[JobKind.TASTE_BUILD]
    input: TasteBuildJobInputResponse
    result: TasteBuildJobResultResponse | None = Field(description="What the job returned, once done")


class PlaylistDiscoveryCreateJobResponse(BaseJobResponse):
    kind: Literal[JobKind.PLAYLIST_DISCOVERY_CREATE]
    input: PlaylistDiscoveryCreateJobInputResponse
    result: PlaylistCreateJobResultResponse | None = Field(description="What the job returned, once done")


class PlaylistExplorationCreateJobResponse(BaseJobResponse):
    kind: Literal[JobKind.PLAYLIST_EXPLORATION_CREATE]
    input: PlaylistExplorationCreateJobInputResponse
    result: PlaylistCreateJobResultResponse | None = Field(description="What the job returned, once done")


class PlaylistHistoryCreateJobResponse(BaseJobResponse):
    kind: Literal[JobKind.PLAYLIST_HISTORY_CREATE]
    input: PlaylistHistoryCreateJobInputResponse
    result: PlaylistCreateJobResultResponse | None = Field(description="What the job returned, once done")


# A job of any kind, its input and result typed by its `kind`. A `type` statement: the schema gets its name, not the
# whole union spelled out in the name of every page of jobs
type JobResponse = Annotated[
    TrackHistoryImportJobResponse
    | TasteBuildJobResponse
    | PlaylistDiscoveryCreateJobResponse
    | PlaylistExplorationCreateJobResponse
    | PlaylistHistoryCreateJobResponse,
    Field(discriminator="kind"),
]

JobResponseAdapter: Final[TypeAdapter[JobResponse]] = TypeAdapter(JobResponse)
