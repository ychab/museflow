from pathlib import Path
from typing import Annotated
from typing import Any
from typing import Final

from pydantic import EmailStr
from pydantic import TypeAdapter

import typer

from museflow.application.inputs.enrich import EnrichmentEntryInput
from museflow.application.use_cases.track_enrichment_import import ImportEnrichmentResult
from museflow.application.use_cases.track_enrichment_import import import_enrichment
from museflow.application.use_cases.user_get import get_user
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.enrich import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.utils.files import read_yaml

EnrichmentEntryInputsAdapter: Final[TypeAdapter[list[EnrichmentEntryInput]]] = TypeAdapter(list[EnrichmentEntryInput])


@app.command("import", help="Import track enrichment data (genres, moods and sung languages) from a YAML file.")
def enrich_import_command(
    email: EmailOption,
    input_path: Annotated[Path, typer.Option("--input", help="Path to the input YAML file")],
) -> None:
    data = read_yaml(input_path)

    try:
        result = run_logic(enrich_import_logic(email=email, data=data))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    typer.secho(
        f"Imported enrichment for {result.imported_count} track(s) "
        f"({result.not_found_count} fingerprints not found in DB).",
        fg=typer.colors.GREEN,
    )


async def enrich_import_logic(email: EmailStr, data: list[Any]) -> ImportEnrichmentResult:
    entries = EnrichmentEntryInputsAdapter.validate_python(data)

    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    return await import_enrichment(user_id=user.id, entries=entries, uow=uow)
