from dataclasses import dataclass

import typer

from museflow.application.use_cases.playback_control import ControlPlaybackUseCase
from museflow.application.use_cases.track_rate import RateTrackUseCase
from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.entities.track import UserTrack
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import ProviderNoActiveDeviceError
from museflow.domain.exceptions import ProviderPlaybackRefusedError
from museflow.domain.exceptions import ProviderPremiumRequiredError
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.exceptions import TrackNotLinkedError
from museflow.infrastructure.settings.app import app_settings


@dataclass(frozen=True, kw_only=True)
class RateAnswer:
    rated: bool = False
    rating_skipped: bool = False
    track_blacklisted: bool = False
    artist_blacklisted: bool = False


async def play_track(use_case: ControlPlaybackUseCase, user_track: UserTrack) -> bool:
    """Plays the track, asking once to start a device; returns False when there is still none.

    A track the provider can't play now returns True: it is rated all the same.
    """
    is_retry = False

    while True:
        try:
            await use_case.play(user_track.id)
        except ProviderNoActiveDeviceError:
            if is_retry:
                typer.secho("  Device still unavailable — stopping session.", fg=typer.colors.RED, err=True)
                return False

            typer.secho("  No active device found.", fg=typer.colors.YELLOW)
            input("  Start playback on your device and press Enter to retry...")
            is_retry = True
        except TrackNotLinkedError:
            typer.secho("  Not linked to the provider: not played.", fg=typer.colors.YELLOW)
            return True
        except (ProviderPlaybackRefusedError, ProviderRateLimitExceededError, ProviderRequestError) as e:
            typer.secho(f"  Not played: {e}", fg=typer.colors.YELLOW)
            return True
        else:
            typer.echo("  ▶ Playing...")
            return True


async def pause_playback(use_case: ControlPlaybackUseCase) -> None:
    """Pauses the last track once the session is over; a failure only warns, as the ratings are already saved."""
    try:
        await use_case.pause()
    except (
        ProviderAuthTokenNotFoundError,
        ProviderNoActiveDeviceError,
        ProviderPlaybackRefusedError,
        ProviderPremiumRequiredError,
        ProviderRateLimitExceededError,
        ProviderRequestError,
    ):
        typer.secho("\nPlayback not paused: pause it on your device.", fg=typer.colors.YELLOW)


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
