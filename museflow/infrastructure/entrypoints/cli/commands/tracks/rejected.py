from typing import Annotated

from pydantic import EmailStr

import typer
from rich.table import Table

from museflow.application.use_cases.track_rejection_list import get_track_rejections
from museflow.application.use_cases.user_get import get_user
from museflow.domain.exceptions import UserNotFoundError
from museflow.domain.value_objects.track import TrackRejection
from museflow.infrastructure.entrypoints.cli.commands.tracks import app
from museflow.infrastructure.entrypoints.cli.commands.tracks import console
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption


@app.command("rejected", help="Show the tracks the user probably dislikes: skipped again and again, never played.")
def tracks_rejected_command(
    email: EmailOption,
    limit: Annotated[int | None, typer.Option(help="Max rows in the table (all by default)", min=1)] = None,
) -> None:
    try:
        rejections = run_logic(tracks_rejected_logic(email=email, limit=limit))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if not rejections:
        typer.secho("No rejected tracks found.", fg=typer.colors.YELLOW)
        return

    table = Table(title="Rejected Tracks")
    table.add_column("#", justify="right", style="dim")
    table.add_column("Artist(s)")
    table.add_column("Track")
    table.add_column("Skips", justify="center")
    table.add_column("Days", justify="center")
    for i, rejection in enumerate(rejections, start=1):
        track = rejection.track
        table.add_row(str(i), ", ".join(track.artists), track.name, str(rejection.skips), str(rejection.days))
    console.print(table)


async def tracks_rejected_logic(email: EmailStr, limit: int | None) -> list[TrackRejection]:
    uow = get_wiring().build_unit_of_work()

    user = await get_user(email=email, uow=uow)

    return await get_track_rejections(user_id=user.id, limit=limit, uow=uow)
