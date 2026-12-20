from dataclasses import replace
from pathlib import Path
from typing import Annotated
from typing import Any
from typing import Final

from pydantic import EmailStr
from pydantic import TypeAdapter

import typer

from museflow.application.use_cases.taste_profile_import import import_taste_profiles
from museflow.application.use_cases.user_get import get_user
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.taste import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.parsers import TasteProfileTitleAdapter
from museflow.infrastructure.entrypoints.cli.utils.files import read_yaml

TasteProfilesAdapter: Final[TypeAdapter[list[TasteProfile]]] = TypeAdapter(list[TasteProfile])


@app.command("import", help="Import taste profiles from a YAML file.")
def taste_import_command(
    email: EmailOption,
    input_path: Annotated[Path, typer.Option("--input", help="Path to the input YAML file")],
) -> None:
    data = read_yaml(input_path)

    try:
        taste_profiles = run_logic(taste_import_logic(email=email, data=data))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    names = ", ".join(f"'{profile.name}'" for profile in taste_profiles)
    typer.secho(f"Imported {len(taste_profiles)} taste profile(s): {names}", fg=typer.colors.GREEN)


async def taste_import_logic(email: EmailStr, data: list[dict[str, Any]]) -> list[TasteProfile]:
    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    # Only the title is bounded: the profile's data, stored as JSON, has the size cap of the file as its only guard
    taste_profiles = [
        replace(profile, title=TasteProfileTitleAdapter.validate_python(profile.title))
        for profile in TasteProfilesAdapter.validate_python(data)
    ]

    return await import_taste_profiles(user_id=user.id, taste_profiles=taste_profiles, uow=uow)
