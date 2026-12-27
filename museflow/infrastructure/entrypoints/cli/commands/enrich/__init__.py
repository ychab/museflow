import typer

app = typer.Typer()

import museflow.infrastructure.entrypoints.cli.commands.enrich.tracks  # noqa: F401,E402
