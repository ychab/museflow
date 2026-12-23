from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Annotated

from pydantic import EmailStr

import typer

from museflow.application.use_cases.playback_control import ControlPlaybackUseCase
from museflow.application.use_cases.track_rate import RateTrackUseCase
from museflow.application.use_cases.user_get import get_user
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import ProviderPremiumRequiredError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.rate import app
from museflow.infrastructure.entrypoints.cli.commands.rate.utils import RateAnswer
from museflow.infrastructure.entrypoints.cli.commands.rate.utils import pause_playback
from museflow.infrastructure.entrypoints.cli.commands.rate.utils import play_track
from museflow.infrastructure.entrypoints.cli.commands.rate.utils import rate_track
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import init_logic_runner
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.parsers import parse_track_name_filter


@dataclass(frozen=True, kw_only=True)
class RateHistoryResult:
    no_tracks: bool = False
    rated_count: int = 0
    blacklist_track_count: int = 0
    blacklist_artist_count: int = 0
    rating_skipped_count: int = 0


@app.command("history", help="Interactively rate unrated history tracks ordered by play count.")
def rate_history_command(
    email: EmailOption,
    limit: Annotated[int, typer.Option(help="Maximum number of tracks to rate", min=1)] = 10,
    reset: Annotated[
        bool, typer.Option("--reset", help="Clear all existing history track scores and rating skips before rating")
    ] = False,
    play: Annotated[bool, typer.Option("--play", help="Play each track before rating")] = False,
    play_provider: Annotated[
        MusicProvider | None,
        typer.Option("--play-provider", help="Provider to use for playback (default: spotify). Requires --play."),
    ] = None,
    artist: Annotated[
        str | None,
        typer.Option("--artist", help="Filter by primary artist (case-insensitive)", parser=parse_track_name_filter),
    ] = None,
) -> None:
    if play_provider is not None and not play:
        raise typer.BadParameter("--play-provider requires --play")

    if reset:
        typer.confirm("This will clear all history track scores and rating skips. Continue?", abort=True)

    try:
        # One runner for both steps: the reset count prints before the rating loop starts.
        with init_logic_runner() as runner:
            if reset:
                count = runner.run(rate_history_reset_logic(email=email))
                typer.secho(f"Reset {count} track(s).", fg=typer.colors.YELLOW)

            result = runner.run(
                rate_history_logic(
                    email=email,
                    limit=limit,
                    provider=(play_provider or MusicProvider.SPOTIFY) if play else None,
                    artist=artist,
                )
            )
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except ProviderAuthTokenNotFoundError as e:
        typer.secho(f"Error: {e} Run 'museflow provider connect' first.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    except ProviderPremiumRequiredError as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    # A declined prompt: Typer prints "Aborted.", where the catch-all below would print an empty error.
    except typer.Abort:
        raise
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if result.no_tracks:
        typer.secho("No unrated history tracks.", fg=typer.colors.YELLOW)
        return

    typer.secho(
        f"\nSaved {result.rated_count} rating(s). "
        f"{result.blacklist_track_count} track(s) and {result.blacklist_artist_count} artist(s) blacklisted. "
        f"{result.rating_skipped_count} track(s) permanently skipped.",
        fg=typer.colors.GREEN,
    )


async def rate_history_reset_logic(email: EmailStr) -> int:
    uow = get_wiring().build_unit_of_work()

    user = await get_user(email=email, uow=uow)

    use_case = RateTrackUseCase(user_id=user.id, uow=uow)
    return await use_case.reset_scores(source=TrackSource.HISTORY)


async def rate_history_logic(
    email: EmailStr,
    limit: int,
    provider: MusicProvider | None = None,
    artist: str | None = None,
) -> RateHistoryResult:
    async with AsyncExitStack() as stack:
        wiring = get_wiring()
        uow = wiring.build_unit_of_work()

        user = await get_user(email=email, uow=uow)

        playback: ControlPlaybackUseCase | None = None
        if provider is not None:
            provider_library = await stack.enter_async_context(
                wiring.build_provider_library(provider, user=user, uow=uow, interactive=True)
            )
            playback = ControlPlaybackUseCase(user_id=user.id, uow=uow, provider_library=provider_library)

        use_case = RateTrackUseCase(user_id=user.id, uow=uow)

        tracks = (await use_case.find_history_tracks(limit=limit, artist=artist)).items
        if not tracks:
            return RateHistoryResult(no_tracks=True)

        total = len(tracks)
        answers: list[RateAnswer] = []

        for i, user_track in enumerate(tracks):
            typer.echo(f"\n[{i + 1}/{total}] {user_track} [played: {user_track.played_count}x]")

            if playback is not None and not await play_track(playback, user_track):
                break

            answers.append(await rate_track(use_case, user_track, allow_permanent_skip=True))
        else:
            # Not after a break: no device plays then
            if playback is not None:
                await pause_playback(playback)

    return RateHistoryResult(
        rated_count=sum(answer.rated for answer in answers),
        blacklist_track_count=sum(answer.track_blacklisted for answer in answers),
        blacklist_artist_count=sum(answer.artist_blacklisted for answer in answers),
        rating_skipped_count=sum(answer.rating_skipped for answer in answers),
    )
