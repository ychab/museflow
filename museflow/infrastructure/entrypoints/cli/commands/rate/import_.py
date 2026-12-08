from pathlib import Path
from typing import Annotated
from typing import Any

from pydantic import AfterValidator
from pydantic import EmailStr
from pydantic import TypeAdapter

import typer

from museflow.application.inputs.rate import RatingEntryInput
from museflow.application.use_cases.track_ratings_import import ImportRatingsResult
from museflow.application.use_cases.track_ratings_import import import_ratings
from museflow.application.use_cases.user_get import get_user
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.const import FINGERPRINT_MAX_LENGTH
from museflow.infrastructure.const import TRACK_NAME_MAX_LENGTH
from museflow.infrastructure.entrypoints.cli.commands.rate import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.utils.files import read_yaml
from museflow.infrastructure.utils.text import is_track_name_too_long


@app.command("import", help="Import track ratings from a YAML file.")
def rate_import_command(
    email: EmailOption,
    input_path: Annotated[Path, typer.Option("--input", help="Path to the input YAML file")],
) -> None:
    data = read_yaml(input_path)

    try:
        result = run_logic(rate_import_logic(email=email, data=data))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    typer.secho(
        f"Imported {result.imported_count} score(s) and {result.skipped_count} permanent skip(s), "
        f"recreated {result.created_count} missing track(s) "
        f"({result.not_found_count} fingerprints not found in DB).",
        fg=typer.colors.GREEN,
    )


async def rate_import_logic(email: EmailStr, data: list[Any]) -> ImportRatingsResult:
    entries = TypeAdapter(list[Annotated[RatingEntryInput, AfterValidator(_check_bounds)]]).validate_python(data)

    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    return await import_ratings(user_id=user.id, entries=entries, uow=uow)


def _check_bounds(entry: RatingEntryInput) -> RatingEntryInput:
    # A file of the operator is no more trusted than any outside value: the whole file is refused before any write
    if is_track_name_too_long(entry.name, entry.album_name, *entry.artists):
        raise ValueError(f"A name over {TRACK_NAME_MAX_LENGTH} characters")
    if len(entry.fingerprint) > FINGERPRINT_MAX_LENGTH:
        raise ValueError(f"A fingerprint over {FINGERPRINT_MAX_LENGTH} characters")
    return entry
