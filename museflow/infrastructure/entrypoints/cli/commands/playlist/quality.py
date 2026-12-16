from typing import Annotated

from pydantic import EmailStr

import typer
from rich.console import Console
from rich.table import Table

from museflow.application.outputs.playlist import PlaylistQualitySummary
from museflow.application.use_cases.playlist_quality_get import get_playlist_quality
from museflow.application.use_cases.user_get import get_user
from museflow.domain.enums import PlaylistQualityGroupBy
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.playlist import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.parsers import parse_email

console = Console()


@app.command("quality")
def playlist_quality_command(
    email: Annotated[
        str | None, typer.Option(help="User email address (all the users when omitted)", parser=parse_email)
    ] = None,
    group_by: Annotated[
        list[PlaylistQualityGroupBy] | None,
        typer.Option("--by", help="Group the playlists by, repeatable to combine groupings (default: model)"),
    ] = None,
) -> None:
    """Show what the users think of the playlists the advisor made: their verdicts and the ratings of the tracks."""
    group_by = group_by or [PlaylistQualityGroupBy.MODEL]
    if len(set(group_by)) < len(group_by):
        raise typer.BadParameter("each --by may only be given once")

    try:
        summary = run_logic(playlist_quality_logic(email=email, group_by=group_by))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if not summary.groups:
        typer.secho("No discovery nor exploration playlist yet.", fg=typer.colors.YELLOW)
        return

    total = summary.total
    table = Table(title="Playlist quality", show_footer=True)
    for index, grouping in enumerate(group_by):
        table.add_column(grouping.value.capitalize(), footer="Total" if index == 0 else "", overflow="fold")
    table.add_column("Playlists", justify="right", footer=str(total.playlists))
    table.add_column("Verdicts", justify="right", footer=str(total.verdicts))
    table.add_column("Up", justify="right", footer=_format_share(total.up_share))
    table.add_column("Mean rating", justify="right", footer=_format_rating(total.rate_avg))
    table.add_column("Tracks rated", justify="right", footer=_format_share(total.rated_share))
    for group in summary.groups:
        table.add_row(
            *[value if value is not None else "(none)" for value in group.values],
            str(group.totals.playlists),
            str(group.totals.verdicts),
            _format_share(group.totals.up_share),
            _format_rating(group.totals.rate_avg),
            _format_share(group.totals.rated_share),
        )
    console.print(table)


async def playlist_quality_logic(
    email: EmailStr | None,
    group_by: list[PlaylistQualityGroupBy],
) -> PlaylistQualitySummary:
    uow = get_wiring().build_unit_of_work()

    user_id = None
    if email is not None:
        user = await get_user(email=email, uow=uow)
        user_id = user.id

    return await get_playlist_quality(user_id=user_id, group_by=group_by, uow=uow)


def _format_share(share: float | None) -> str:
    return f"{share:.0%}" if share is not None else "—"


def _format_rating(rating: float | None) -> str:
    return f"{rating:.1f}" if rating is not None else "—"
