from typing import Annotated

from pydantic import EmailStr

import typer
from rich.table import Table

from museflow.application.use_cases.stats_top_tracks_get import get_top_tracks
from museflow.application.use_cases.user_get import get_user
from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import TrackSortBy
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.stats import app
from museflow.infrastructure.entrypoints.cli.commands.stats import console
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.parsers import validate_score_range


@app.command("tracks", help="Show top rated tracks.")
def stats_tracks_command(
    email: EmailOption,
    score_min: Annotated[
        int | None,
        typer.Option(
            "--score-min",
            help="Minimum score filter (0-10)",
            min=TRACK_SCORE_MIN,
            max=TRACK_SCORE_MAX,
        ),
    ] = None,
    score_max: Annotated[
        int | None,
        typer.Option(
            "--score-max",
            help="Maximum score filter (0-10)",
            min=TRACK_SCORE_MIN,
            max=TRACK_SCORE_MAX,
        ),
    ] = None,
    sort: Annotated[TrackSortBy, typer.Option("--sort", help="Ranking strategy")] = TrackSortBy.SCORE,
    limit: Annotated[int, typer.Option(help="Max rows in the table", min=1)] = 20,
) -> None:
    validate_score_range(score_min, score_max)

    try:
        tracks = run_logic(
            stats_tracks_logic(
                email=email,
                limit=limit,
                score_min=score_min,
                score_max=score_max,
                sort=sort,
            )
        )
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if not tracks:
        typer.secho("No rated tracks found.", fg=typer.colors.YELLOW)
        return

    table = Table(title="Top Tracks")
    table.add_column("#", justify="right", style="dim")
    table.add_column("Artist(s)")
    table.add_column("Track")
    table.add_column("Score", justify="center")
    table.add_column("Played", justify="center")
    for i, user_track in enumerate(tracks, start=1):
        track = user_track.track
        table.add_row(
            str(i), ", ".join(track.artists), track.name, str(user_track.score), str(user_track.played_count)
        )
    console.print(table)


async def stats_tracks_logic(
    email: EmailStr,
    limit: int,
    score_min: int | None,
    score_max: int | None,
    sort: TrackSortBy,
) -> list[UserTrack]:
    uow = get_wiring().build_unit_of_work()

    user = await get_user(email=email, uow=uow)

    return await get_top_tracks(
        user_id=user.id, score_min=score_min, score_max=score_max, sort=sort, limit=limit, uow=uow
    )
