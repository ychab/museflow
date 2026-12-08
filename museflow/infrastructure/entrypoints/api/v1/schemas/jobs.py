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
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTag
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistHistoryOrderBy

# What the user can do about each failure: a client shows it, or its own text for the code
_JOB_ERROR_MESSAGES: Final[dict[JobErrorCode, str]] = {
    JobErrorCode.USER_NOT_FOUND: "The account was deleted",
    JobErrorCode.LLM_BUDGET_EXCEEDED: (
        "The LLM budget of the period is spent: post the job again from retry_at, an enrichment or a taste build "
        "resumes where it stopped"
    ),
    JobErrorCode.RATE_LIMITED: "A service refused too many calls: post the job again in a few minutes",
    JobErrorCode.PROVIDER_NOT_CONNECTED: "The music provider is not connected: connect it, then post the job again",
    JobErrorCode.ARCHIVE_INVALID: "The archive can't be read, or is too large: upload another export",
    JobErrorCode.HISTORY_FILES_NOT_FOUND: (
        "The archive holds no streaming history file: upload the extended streaming history export"
    ),
    JobErrorCode.HISTORY_INVALID_FORMAT: "A streaming history file is not in the provider's format",
    JobErrorCode.ENRICHMENT_ABORTED: (
        "The enrichment stopped: post the job again later, it resumes with the tracks left"
    ),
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
    tracks_created: int
    tracks_purged: int


class TrackEnrichJobInputResponse(BaseModel):
    fields: list[EnrichField]
    # A default: the jobs queued before the reset existed have none in their JSON
    reset: bool = Field(default=False, description="The fields were cleared on every track when the job was queued")


class TrackEnrichJobResultResponse(BaseModel):
    """The report of the enrichment. A job resumed after its worker died counts the tracks enriched by its last try
    only."""

    enriched_count: int
    error_count: int = Field(description="The batches of tracks that failed: their tracks are left for the next job")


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
    profile_name: str = Field(description="The taste profile guiding the advisor, the latest one when none was asked")
    title: str | None
    playlist_limit: int


class PlaylistExplorationCreateJobInputResponse(BaseModel):
    provider: MusicProvider
    prompt: str | None
    title: str | None
    playlist_limit: int


class PlaylistHistoryCreateJobInputResponse(BaseModel):
    provider: MusicProvider
    name_suffix: str | None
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
    name: str
    tracks_count: int = Field(description="The tracks of the playlist, fewer than asked when too few were found")


class JobErrorResponse(BaseModel):
    """Why the job failed: the code to switch on, what the user can do, and from when posting it again may succeed."""

    model_config = ConfigDict(from_attributes=True)

    code: JobErrorCode
    retry_at: datetime | None = Field(description="From when posting the job again may succeed, when known")

    @computed_field
    def message(self) -> str:
        return _JOB_ERROR_MESSAGES[self.code]


class BaseJobResponse(BaseModel):
    """What every kind of job answers; each kind adds its `kind`, `input` and `result`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: JobStatus
    error: JobErrorResponse | None = Field(description="Why the job failed, once failed")
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class TrackHistoryImportJobResponse(BaseJobResponse):
    kind: Literal[JobKind.TRACK_HISTORY_IMPORT]
    input: TrackHistoryImportJobInputResponse
    result: TrackHistoryImportJobResultResponse | None = Field(description="What the job returned, once done")


class TrackEnrichJobResponse(BaseJobResponse):
    kind: Literal[JobKind.TRACK_ENRICH]
    input: TrackEnrichJobInputResponse
    result: TrackEnrichJobResultResponse | None = Field(description="What the job returned, once done")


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


# A job of any kind, its input and result typed by its `kind`
JobResponse = Annotated[
    TrackHistoryImportJobResponse
    | TrackEnrichJobResponse
    | TasteBuildJobResponse
    | PlaylistDiscoveryCreateJobResponse
    | PlaylistExplorationCreateJobResponse
    | PlaylistHistoryCreateJobResponse,
    Field(discriminator="kind"),
]

JobResponseAdapter: Final[TypeAdapter[JobResponse]] = TypeAdapter(JobResponse)
