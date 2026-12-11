from pathlib import Path
from typing import Annotated
from typing import Any
from typing import Final

from pydantic import TypeAdapter

import typer

from museflow.application.inputs.enrich import EnrichmentEntryInput
from museflow.application.use_cases.track_enrichment_import import ImportEnrichmentResult
from museflow.application.use_cases.track_enrichment_import import import_enrichment
from museflow.infrastructure.entrypoints.cli.commands.enrich import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.utils.files import read_yaml

EnrichmentEntryInputsAdapter: Final[TypeAdapter[list[EnrichmentEntryInput]]] = TypeAdapter(list[EnrichmentEntryInput])


@app.command(
    "import", help="Import the enrichment data of the catalog (genres, moods and sung languages) from a YAML file."
)
def enrich_import_command(
    input_path: Annotated[Path, typer.Option("--input", help="Path to the input YAML file")],
) -> None:
    data = read_yaml(input_path)

    try:
        result = run_logic(enrich_import_logic(data=data))
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    typer.secho(
        f"Imported enrichment for {result.imported_count} track(s) "
        f"({result.not_found_count} fingerprints not found in DB).",
        fg=typer.colors.GREEN,
    )


async def enrich_import_logic(data: list[Any]) -> ImportEnrichmentResult:
    entries = EnrichmentEntryInputsAdapter.validate_python(data)

    return await import_enrichment(entries=entries, uow=get_wiring().build_unit_of_work())
