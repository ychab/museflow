import uuid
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
from museflow.domain.exceptions import PlaylistNotFoundError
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


@dataclass(frozen=True, kw_only=True)
class RatePlaylistResult:
    no_tracks: bool = False
    rated_count: int = 0
    blacklist_track_count: int = 0
    blacklist_artist_count: int = 0


@app.command(
    "playlist",
    help="Interactively rate tracks in a playlist, or all unrated discovery tracks if no playlist is specified.",
)
def rate_playlist_command(
    email: EmailOption,
    playlist_id: Annotated[uuid.UUID | None, typer.Argument(help="Playlist UUID to rate")] = None,
    reset: Annotated[
        bool,
        typer.Option(
            "--reset",
            help="Clear all existing discovery track scores and rating skips before rating (without a playlist)",
        ),
    ] = False,
    limit: Annotated[int, typer.Option(help="Max unrated tracks to show (queue mode only)", min=1)] = 20,
    play: Annotated[bool, typer.Option("--play", help="Play each track before rating")] = False,
    play_provider: Annotated[
        MusicProvider | None,
        typer.Option("--play-provider", help="Provider to use for playback (default: spotify). Requires --play."),
    ] = None,
) -> None:
    if play_provider is not None and not play:
        raise typer.BadParameter("--play-provider requires --play")
    # The scores of a source are cleared, not those of one playlist: with a playlist, it would clear far more
    if reset and playlist_id is not None:
        raise typer.BadParameter("--reset clears every discovery track score: it takes no playlist")

    if reset:
        typer.confirm("This will clear all discovery track scores and rating skips. Continue?", abort=True)

    try:
        # One runner for both steps: the reset count prints before the rating loop starts.
        with init_logic_runner() as runner:
            if reset:
                count = runner.run(rate_playlist_reset_logic(email=email))
                typer.secho(f"Reset {count} track(s).", fg=typer.colors.YELLOW)

            result = runner.run(
                rate_playlist_logic(
                    email=email,
                    playlist_id=playlist_id,
                    limit=limit,
                    provider=(play_provider or MusicProvider.SPOTIFY) if play else None,
                )
            )
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except PlaylistNotFoundError as e:
        typer.secho(f"Playlist {playlist_id} not found.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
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
        message = f"Playlist {playlist_id} has no tracks." if playlist_id else "No unrated discovery tracks."
        typer.secho(message, fg=typer.colors.YELLOW)
        return

    typer.secho(
        f"\nSaved {result.rated_count} rating(s). "
        f"{result.blacklist_track_count} track(s) and {result.blacklist_artist_count} artist(s) blacklisted.",
        fg=typer.colors.GREEN,
    )


async def rate_playlist_reset_logic(email: EmailStr) -> int:
    uow = get_wiring().build_unit_of_work()

    user = await get_user(email=email, uow=uow)

    use_case = RateTrackUseCase(user_id=user.id, uow=uow)
    return await use_case.reset_scores(source=TrackSource.DISCOVERY)


async def rate_playlist_logic(
    email: EmailStr,
    playlist_id: uuid.UUID | None,
    limit: int = 20,
    provider: MusicProvider | None = None,
) -> RatePlaylistResult:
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

        if playlist_id is not None:
            tracks = await use_case.find_playlist_tracks(playlist_id=playlist_id)
        else:
            tracks = (await use_case.find_discovery_tracks(limit=limit)).items

        if not tracks:
            return RatePlaylistResult(no_tracks=True)

        total = len(tracks)
        answers: list[RateAnswer] = []

        for i, user_track in enumerate(tracks):
            score_display = f"{user_track.score}/10" if user_track.score is not None else "unrated"
            typer.echo(f"\n[{i + 1}/{total}] {user_track} [current: {score_display}]")

            if playback is not None and not await play_track(playback, user_track):
                break

            answers.append(await rate_track(use_case, user_track, allow_permanent_skip=False))
        else:
            # Not after a break: no device plays then
            if playback is not None:
                await pause_playback(playback)

    return RatePlaylistResult(
        rated_count=sum(answer.rated for answer in answers),
        blacklist_track_count=sum(answer.track_blacklisted for answer in answers),
        blacklist_artist_count=sum(answer.artist_blacklisted for answer in answers),
    )
