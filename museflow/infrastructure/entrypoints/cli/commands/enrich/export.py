from pathlib import Path
from typing import Annotated
from typing import Any

import typer

from museflow.application.use_cases.track_enrichment_export import export_enrichment
from museflow.infrastructure.entrypoints.cli.commands.enrich import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.utils.files import write_yaml


@app.command(
    "export", help="Export the enrichment data of the catalog (genres, moods and sung languages) to a YAML file."
)
def enrich_export_command(
    output: Annotated[Path, typer.Option(help="Path to the output YAML file")],
) -> None:
    try:
        data = run_logic(enrich_export_logic())
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    write_yaml(output, data)

    typer.secho(
        f"Exported enrichment for {len(data)} track(s) to {output}",
        fg=typer.colors.GREEN,
    )


async def enrich_export_logic() -> list[dict[str, Any]]:
    tracks = await export_enrichment(uow=get_wiring().build_unit_of_work())

    return [
        {
            "fingerprint": t.fingerprint,
            "genres": [g.value for g in t.genres],
            "moods": [m.value for m in t.moods],
            "locales": t.locales,
        }
        for t in tracks
    ]
