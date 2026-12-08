import typer

app = typer.Typer()

import museflow.infrastructure.entrypoints.cli.commands.llm.export  # noqa: E402,F401
import museflow.infrastructure.entrypoints.cli.commands.llm.import_  # noqa: E402,F401
import museflow.infrastructure.entrypoints.cli.commands.llm.usage  # noqa: E402,F401
from museflow.infrastructure.entrypoints.cli.commands.llm import budget  # noqa: E402

app.add_typer(budget.app, name="budget", help="Cap what a user may spend on LLM calls through the API")
