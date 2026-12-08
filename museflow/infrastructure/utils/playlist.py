import math
import uuid

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistConfigInput
from museflow.application.inputs.explore import CreateExplorationPlaylistConfigInput
from museflow.domain.enums import DiscoveryFocus
from museflow.infrastructure.config.settings.app import app_settings


def build_discovery_playlist_config(
    *,
    prompt: str | None,
    focus: DiscoveryFocus | None,
    profile_name: str | None,
    title: str | None,
    playlist_limit: int,
    dry_run: bool = False,
    job_id: uuid.UUID | None = None,
) -> CreateDiscoveryPlaylistConfigInput:
    """The user's choices, tuned by the settings: the CLI and the worker run the same discovery."""
    return CreateDiscoveryPlaylistConfigInput(
        prompt=prompt,
        focus=focus,
        profile_name=profile_name,
        title=title,
        advisor_limit=math.ceil(playlist_limit * app_settings.DISCOVERY_ADVISOR_LIMIT_RATIO),
        artist_tracks_pages=app_settings.DISCOVERY_ARTIST_TRACKS_PAGES,
        requested_artist_tracks_pages=app_settings.DISCOVERY_REQUESTED_ARTIST_TRACKS_PAGES,
        liked_tracks_score_threshold=app_settings.DISCOVERY_LIKED_SCORE_THRESHOLD,
        liked_tracks_limit=app_settings.DISCOVERY_LIKED_TRACKS_LIMIT,
        disliked_tracks_score_threshold=app_settings.DISCOVERY_DISLIKED_SCORE_THRESHOLD,
        disliked_tracks_limit=app_settings.DISCOVERY_DISLIKED_TRACKS_LIMIT,
        covered_artists_limit=app_settings.DISCOVERY_COVERED_ARTISTS_LIMIT,
        playlist_limit=playlist_limit,
        max_attempts=app_settings.DISCOVERY_MAX_ATTEMPTS,
        max_tracks_per_artist=app_settings.DISCOVERY_MAX_TRACKS_PER_ARTIST,
        dry_run=dry_run,
        job_id=job_id,
    )


def build_exploration_playlist_config(
    *,
    prompt: str | None,
    title: str | None,
    playlist_limit: int,
    dry_run: bool = False,
    job_id: uuid.UUID | None = None,
) -> CreateExplorationPlaylistConfigInput:
    """The user's choices, tuned by the settings: the CLI and the worker run the same exploration."""
    return CreateExplorationPlaylistConfigInput(
        prompt=prompt,
        title=title,
        artists_limit=app_settings.EXPLORE_ARTISTS_LIMIT,
        artists_per_attempt=app_settings.EXPLORE_ARTISTS_PER_ATTEMPT,
        ratings_confidence=app_settings.STATS_BAYESIAN_CONFIDENCE,
        picks_limit=math.ceil(playlist_limit * app_settings.DISCOVERY_ADVISOR_LIMIT_RATIO),
        catalogue_tracks_pages=app_settings.DISCOVERY_REQUESTED_ARTIST_TRACKS_PAGES,
        artist_tracks_concurrency=app_settings.EXPLORE_ARTISTS_CONCURRENCY,
        playlist_limit=playlist_limit,
        max_attempts=app_settings.DISCOVERY_MAX_ATTEMPTS,
        max_tracks_per_artist=app_settings.DISCOVERY_MAX_TRACKS_PER_ARTIST,
        liked_tracks_score_threshold=app_settings.DISCOVERY_LIKED_SCORE_THRESHOLD,
        liked_tracks_limit=app_settings.DISCOVERY_LIKED_TRACKS_LIMIT,
        dry_run=dry_run,
        job_id=job_id,
    )
