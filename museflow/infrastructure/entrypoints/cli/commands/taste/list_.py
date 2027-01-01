from pydantic import EmailStr

import typer
from rich.markup import escape
from rich.table import Table

from museflow.application.use_cases.taste_profile_list import get_taste_profiles
from museflow.application.use_cases.user_get import get_user
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.taste import app
from museflow.infrastructure.entrypoints.cli.commands.taste import console
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption


@app.command("list", help="List all taste profiles for a user.")
def taste_list_command(
    email: EmailOption,
) -> None:
    try:
        profiles = run_logic(taste_list_logic(email=email))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if not profiles:
        typer.secho("No taste profiles found.", fg=typer.colors.YELLOW)
        return

    table = Table(title="Taste Profiles")
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("Name")
    table.add_column("Title")
    table.add_column("Default")
    table.add_column("Logic")
    table.add_column("Status")
    table.add_column("Tracks")
    table.add_column("Updated At")

    for profile in profiles:
        table.add_row(
            str(profile.id),
            profile.name,
            escape(profile.title),
            "✓" if profile.is_default else "",
            profile.logic_version,
            profile.status.value,
            str(profile.tracks_count),
            profile.updated_at.strftime("%Y-%m-%d %H:%M:%S"),
        )

    console.print(table)


async def taste_list_logic(email: EmailStr) -> list[TasteProfile]:
    uow = get_wiring().build_unit_of_work()

    user = await get_user(email=email, uow=uow)

    return (await get_taste_profiles(user_id=user.id, uow=uow)).items
