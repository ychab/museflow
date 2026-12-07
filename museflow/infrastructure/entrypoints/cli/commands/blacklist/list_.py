from pydantic import EmailStr

import typer
from rich.console import Console
from rich.table import Table

from museflow.application.use_cases.blacklist_list import get_blacklist
from museflow.application.use_cases.user_get import get_user
from museflow.domain.exceptions import UserNotFoundError
from museflow.domain.value_objects.blacklist import UserBlacklist
from museflow.infrastructure.entrypoints.cli.commands.blacklist import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption

console = Console()


@app.command("list", help="List all your blacklisted artists and tracks.")
def blacklist_list_command(
    email: EmailOption,
) -> None:
    try:
        blacklist = run_logic(blacklist_list_logic(email=email))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if blacklist.is_empty:
        typer.secho("Your blacklist is empty.", fg=typer.colors.YELLOW)
        return

    table = Table(title="Your Blacklist")
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("Type")
    table.add_column("Artist Name")
    table.add_column("Track Name")

    for artist in blacklist.artists:
        table.add_row(str(artist.id), "artist", artist.artist_name, "")

    for track in blacklist.tracks:
        table.add_row(str(track.id), "track", track.artist_name, track.name)

    console.print(table)


async def blacklist_list_logic(email: EmailStr) -> UserBlacklist:
    uow = get_wiring().build_unit_of_work()

    user = await get_user(email=email, uow=uow)

    return await get_blacklist(user_id=user.id, uow=uow)
