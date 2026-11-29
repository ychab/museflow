from pydantic import EmailStr

import typer
from rich.console import Console
from rich.table import Table

from museflow.application.outputs.llm import LLMBudgetStatus
from museflow.application.use_cases.llm_budget_list import get_llm_budgets
from museflow.application.use_cases.user_get import get_user
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.cli.commands.llm.budget import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption

console = Console()


@app.command("view", help="Show a user's LLM budgets and what they spent over the current periods.")
def llm_budget_view_command(email: EmailOption) -> None:
    try:
        statuses = run_logic(llm_budget_view_logic(email=email))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if not statuses:
        typer.secho(f"No LLM budget caps the spend of {email}.", fg=typer.colors.YELLOW)
        return

    table = Table(title=f"LLM budgets of {email}")
    table.add_column("Period")
    table.add_column("Budget", justify="right")
    table.add_column("Spent", justify="right")
    table.add_column("Resets at (UTC)")
    for status in statuses:
        table.add_row(
            status.period.value,
            f"${status.amount:.2f}" + (" (default)" if status.is_default else ""),
            f"${status.spent:.4f}",
            status.resets_at.strftime("%Y-%m-%d %H:%M"),
            style="red" if status.spent >= status.amount else None,
        )
    console.print(table)


async def llm_budget_view_logic(email: EmailStr) -> list[LLMBudgetStatus]:
    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    return await get_llm_budgets(user_id=user.id, default_budgets=app_settings.LLM_BUDGETS, uow=uow)
