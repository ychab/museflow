from pathlib import Path
from typing import Annotated
from typing import Any

from pydantic import AfterValidator
from pydantic import EmailStr
from pydantic import TypeAdapter

import typer

from museflow.application.inputs.blacklist import BlacklistImportInput
from museflow.application.use_cases.blacklist_import import ImportBlacklistResult
from museflow.application.use_cases.blacklist_import import import_blacklist
from museflow.application.use_cases.user_get import get_user
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.const import TRACK_NAME_MAX_LENGTH
from museflow.infrastructure.entrypoints.cli.commands.blacklist import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.utils.files import read_yaml
from museflow.infrastructure.utils.text import is_track_name_too_long


@app.command("import", help="Import a blacklist from a YAML file; entries already blacklisted are skipped.")
def blacklist_import_command(
    email: EmailOption,
    input_path: Annotated[Path, typer.Option("--input", help="Path to the input YAML file")],
) -> None:
    data = read_yaml(input_path)

    try:
        result = run_logic(blacklist_import_logic(email=email, data=data))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    typer.secho(
        f"Imported {result.imported_artists_count} artist(s) and {result.imported_tracks_count} track(s) "
        f"({result.skipped_count} already blacklisted).",
        fg=typer.colors.GREEN,
    )


async def blacklist_import_logic(email: EmailStr, data: Any) -> ImportBlacklistResult:
    blacklist_in = TypeAdapter(Annotated[BlacklistImportInput, AfterValidator(_check_bounds)]).validate_python(data)

    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    return await import_blacklist(user_id=user.id, blacklist_in=blacklist_in, uow=uow)


def _check_bounds(blacklist_in: BlacklistImportInput) -> BlacklistImportInput:
    # A file of the operator is no more trusted than any outside value: the whole file is refused before any write
    names = [artist.artist_name for artist in blacklist_in.artists]
    names += [name for track in blacklist_in.tracks for name in (track.name, track.artist_name)]
    if is_track_name_too_long(*names):
        raise ValueError(f"A name over {TRACK_NAME_MAX_LENGTH} characters")
    return blacklist_in
