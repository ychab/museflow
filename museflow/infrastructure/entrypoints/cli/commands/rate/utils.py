from dataclasses import dataclass

import typer

from museflow.application.use_cases.track_rate import RateTrackUseCase
from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.entities.track import Track
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import ProviderNoActiveDeviceError
from museflow.infrastructure.config.settings.app import app_settings


@dataclass(frozen=True, kw_only=True)
class RateAnswer:
    rated: bool = False
    rating_skipped: bool = False
    track_blacklisted: bool = False
    artist_blacklisted: bool = False


async def play_track(use_case: RateTrackUseCase, track: Track, provider: MusicProvider) -> bool:
    """Plays the track, asking once to start a device; returns False when there is still none."""
    try:
        await use_case.play(track)
    except ProviderNoActiveDeviceError:
        typer.secho(f"No active {provider} device found.", fg=typer.colors.YELLOW)
        input("Start playback on your device and press Enter to retry...")

        try:
            await use_case.play(track)
        except ProviderNoActiveDeviceError:
            typer.secho("Device still unavailable — stopping session.", fg=typer.colors.RED, err=True)
            return False

    return True


async def rate_track(use_case: RateTrackUseCase, user_track: UserTrack, allow_permanent_skip: bool) -> RateAnswer:
    """Prompts until a valid answer, saves it, then offers the blacklist for a low score."""
    choices = "s=skip, u=permanently skip" if allow_permanent_skip else "s=skip"

    while True:
        raw = typer.prompt(f"  Rate ({TRACK_SCORE_MIN}-{TRACK_SCORE_MAX}, {choices})", default="s")
        answer = raw.strip().lower()
        if answer == "s":
            return RateAnswer()
        if allow_permanent_skip and answer == "u":
            await use_case.skip_rating(user_track_id=user_track.id)
            return RateAnswer(rating_skipped=True)

        try:
            score = int(answer)
        except ValueError:
            typer.secho("  Invalid input, try again.", fg=typer.colors.YELLOW)
            continue

        if TRACK_SCORE_MIN <= score <= TRACK_SCORE_MAX:
            break

        typer.secho(
            f"  Score must be between {TRACK_SCORE_MIN} and {TRACK_SCORE_MAX}, try again.",
            fg=typer.colors.YELLOW,
        )

    await use_case.rate(user_track_id=user_track.id, score=score)

    track = user_track.track
    track_blacklisted = False
    artist_blacklisted = False
    if score <= app_settings.DISCOVERY_BLACKLIST_SCORE_THRESHOLD:
        if typer.confirm("  ↳ Blacklist this track?", default=False):
            await use_case.blacklist_track(name=track.name, artist_name=track.primary_artist)
            track_blacklisted = True
        if typer.confirm(f'  ↳ Blacklist artist "{track.primary_artist}"?', default=False):
            await use_case.blacklist_artist(artist_name=track.primary_artist)
            artist_blacklisted = True

    return RateAnswer(rated=True, track_blacklisted=track_blacklisted, artist_blacklisted=artist_blacklisted)
