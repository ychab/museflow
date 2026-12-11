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
from museflow.infrastructure.entrypoints.cli.options import PayerEmailOption
from museflow.infrastructure.entrypoints.cli.options import ServiceOption
from museflow.infrastructure.entrypoints.cli.options import resolve_payer_email

console = Console()


@app.command("view", help="Show the LLM budgets of a user, or of the service, and the spend of the current periods.")
def llm_budget_view_command(email: PayerEmailOption = None, service: ServiceOption = False) -> None:
    email = resolve_payer_email(email, service)

    try:
        statuses = run_logic(llm_budget_view_logic(email=email))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    payer = "the service" if email is None else email
    if not statuses:
        typer.secho(f"No LLM budget caps the spend of {payer}.", fg=typer.colors.YELLOW)
        return

    table = Table(title=f"LLM budgets of {payer}")
    table.add_column("Period")
    table.add_column("Budget", justify="right")
    table.add_column("Spent", justify="right")
    table.add_column("Resets at (UTC)")
    for status in statuses:
        table.add_row(
            status.period.value,
            f"${status.amount:.2f}" + (" (default)" if status.is_default and not service else ""),
            f"${status.spent:.4f}",
            status.resets_at.strftime("%Y-%m-%d %H:%M"),
            style="red" if status.spent >= status.amount else None,
        )
    console.print(table)


async def llm_budget_view_logic(email: EmailStr | None) -> list[LLMBudgetStatus]:
    uow = get_wiring().build_unit_of_work()
    if email is None:
        return await get_llm_budgets(user_id=None, default_budgets=app_settings.LLM_SERVICE_BUDGETS, uow=uow)

    user = await get_user(email=email, uow=uow)

    return await get_llm_budgets(user_id=user.id, default_budgets=app_settings.LLM_BUDGETS, uow=uow)
