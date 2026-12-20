from pathlib import Path
from typing import Annotated

from pydantic import EmailStr

import typer

from museflow.application.use_cases.taste_profile_get import get_taste_profile
from museflow.application.use_cases.taste_profile_list import get_taste_profiles
from museflow.application.use_cases.user_get import get_user
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.taste import app
from museflow.infrastructure.entrypoints.cli.commands.taste.import_ import TasteProfilesAdapter
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.parsers import parse_taste_profile_name
from museflow.infrastructure.entrypoints.cli.utils.files import write_yaml


@app.command("export", help="Export taste profiles to a YAML file.")
def taste_export_command(
    *,
    email: EmailOption,
    name: Annotated[
        str | None,
        typer.Option(
            help="Profile name (unique per user); every profile when omitted", parser=parse_taste_profile_name
        ),
    ] = None,
    output: Annotated[Path, typer.Option(help="Path to the output YAML file")],
) -> None:
    try:
        taste_profiles = run_logic(taste_export_logic(email=email, name=name))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except TasteProfileNotFoundError as e:
        raise typer.BadParameter(f"Taste profile not found with name: {name}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    write_yaml(output, TasteProfilesAdapter.dump_python(taste_profiles, mode="json"))

    names = ", ".join(f"'{profile.name}'" for profile in taste_profiles)
    typer.secho(f"Exported {len(taste_profiles)} taste profile(s) to {output}: {names}", fg=typer.colors.GREEN)


async def taste_export_logic(email: EmailStr, name: str | None = None) -> list[TasteProfile]:
    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    if name is None:
        return (await get_taste_profiles(user_id=user.id, uow=uow)).items

    # Exporting one profile reads it exactly as viewing it does.
    return [await get_taste_profile(user_id=user.id, name=name, uow=uow)]
