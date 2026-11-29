from typing import Annotated

from pydantic import EmailStr

import typer

from museflow.application.use_cases.llm_budget_delete import delete_llm_budget
from museflow.application.use_cases.user_get import get_user
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.llm.budget import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption


@app.command("reset", help="Give a user the default LLM budget of a period again.")
def llm_budget_reset_command(
    email: EmailOption,
    period: Annotated[LLMBudgetPeriod, typer.Option(help="The period of the budget")],
) -> None:
    try:
        deleted = run_logic(llm_budget_reset_logic(email=email, period=period))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if deleted:
        typer.secho(f"LLM budget of {email} per {period}: back to the default.", fg=typer.colors.GREEN)
    else:
        typer.secho(f"LLM budget of {email} per {period}: already the default.", fg=typer.colors.YELLOW)


async def llm_budget_reset_logic(email: EmailStr, period: LLMBudgetPeriod) -> bool:
    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    return await delete_llm_budget(user_id=user.id, period=period, uow=uow)
