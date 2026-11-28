import uuid
from dataclasses import dataclass

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from museflow.domain.const import DISCOVERY_PLAYLIST_LIMIT_MAX
from museflow.domain.const import DISCOVERY_PROMPT_MAX_LENGTH
from museflow.domain.const import TASTE_PROFILE_NAME_PATTERN
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import MusicProvider


@dataclass(frozen=True, kw_only=True)
class CreateDiscoveryPlaylistConfigInput:
    """Configuration for the AI taste-driven discovery process.

    Attributes:
        prompt: Optional freeform request for the advisor (genres, moods, themes, in the user's words).
        focus: The discovery focus strategy. Without a prompt it defaults to `expansion`; with a prompt it stays
            unset unless given, as a focus would pull the advisor away from the requested theme.
        profile_name: Optional profile name; if omitted the latest profile is used.
        title: Optional playlist name, used as is; if omitted the name is built from the advisor's suggestion.
        advisor_limit: Number of artists asked from the advisor, then of tracks it may pick among theirs.
        artist_tracks_pages: Search pages of catalogue tracks fetched per suggested artist.
        requested_artist_tracks_pages: Search pages per query of the catalogue search, for an artist whose own tracks
            the request asks for: the plain search's first pages hold their best-known tracks, likely known to the
            user.
        artist_tracks_concurrency: Artists whose catalogue tracks are searched at the same time, few enough for the
            provider not to rate limit the run.
        playlist_limit: Target number of tracks in the generated playlist.
        max_attempts: Maximum number of advisor rounds before stopping.
        max_tracks_per_artist: Maximum tracks per credited artist in the final playlist, except an artist whose own
            tracks the request asks for.
        liked_tracks_score_threshold: Minimum user score for a track to be sent to the advisor as a positive example.
        liked_tracks_limit: Maximum number of liked tracks to send (top-scored first).
        disliked_tracks_score_threshold: Maximum user score for a track to be sent to the advisor as a negative example.
        disliked_tracks_limit: Maximum number of disliked tracks to send (lowest-scored first).
        covered_artists_limit: Maximum number of artists the user owns the most tracks of to send (0 sends none).
        dry_run: If True, skip playlist creation.
        job_id: The job creating the playlist, saved with it: a retry of the job finds it instead of creating another.
    """

    prompt: str | None = None
    focus: DiscoveryFocus | None = None
    profile_name: str | None = None
    title: str | None = None

    advisor_limit: int = 15
    artist_tracks_pages: int = 2
    requested_artist_tracks_pages: int = 10
    artist_tracks_concurrency: int = 4
    playlist_limit: int = 10

    max_attempts: int = 3
    max_tracks_per_artist: int = 3

    liked_tracks_score_threshold: int = 7
    liked_tracks_limit: int = 200

    disliked_tracks_score_threshold: int = 2
    disliked_tracks_limit: int = 50

    covered_artists_limit: int = 100

    dry_run: bool = False
    job_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.artist_tracks_concurrency < 1:
            raise ValueError("artist_tracks_concurrency must be at least 1")
        if self.focus is None and not self.prompt:
            object.__setattr__(self, "focus", DiscoveryFocus.EXPANSION)


class CreateDiscoveryPlaylistJobInput(BaseModel):
    """What a discovery playlist job runs on, kept as its input.

    A Pydantic model: the API validates it as the request body, the job keeps it as JSON, read back with
    `model_validate`. The user's choices only: the tuning comes from the settings. No dry run: its outcome is a list of
    tracks, not a playlist a job can return.
    """

    model_config = ConfigDict(frozen=True)

    provider: MusicProvider = Field(
        default=MusicProvider.SPOTIFY, description="The music provider searched and holding the playlist"
    )
    prompt: str | None = Field(
        default=None,
        min_length=1,
        max_length=DISCOVERY_PROMPT_MAX_LENGTH,
        description='A request for the advisor, in the user\'s words (e.g. "lo-fi jazz and soul for focus")',
    )
    focus: DiscoveryFocus | None = Field(
        default=None, description="The discovery strategy. Default: `expansion` without a prompt, none with one"
    )
    profile_name: str | None = Field(
        default=None,
        pattern=TASTE_PROFILE_NAME_PATTERN,
        description="The taste profile guiding the advisor. Default: the latest one",
    )
    title: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        description="The playlist name, used as is. Default: the advisor's suggestion with a timestamp",
    )
    playlist_limit: int = Field(
        default=CreateDiscoveryPlaylistConfigInput.playlist_limit,
        ge=1,
        le=DISCOVERY_PLAYLIST_LIMIT_MAX,
        description="The tracks the playlist aims at",
    )
