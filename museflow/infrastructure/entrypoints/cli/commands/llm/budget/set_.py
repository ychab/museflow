from decimal import Decimal
from typing import Annotated

from pydantic import EmailStr

import typer

from museflow.application.use_cases.llm_budget_set import set_llm_budget
from museflow.application.use_cases.user_get import get_user
from museflow.domain.entities.llm import LLMBudget
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.llm.budget import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.parsers import parse_amount


@app.command("set", help="Give a user an LLM budget of their own for a period, in place of the default.")
def llm_budget_set_command(
    email: EmailOption,
    period: Annotated[LLMBudgetPeriod, typer.Option(help="The period the budget caps")],
    amount: Annotated[
        Decimal,
        typer.Option(
            help="The most the user may spend over the period, in USD; 0 forbids any paid job", parser=parse_amount
        ),
    ],
) -> None:
    try:
        budget = run_logic(llm_budget_set_logic(email=email, period=period, amount=amount))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    typer.secho(f"LLM budget of {email} per {budget.period}: ${budget.amount:.2f}.", fg=typer.colors.GREEN)


async def llm_budget_set_logic(email: EmailStr, period: LLMBudgetPeriod, amount: Decimal) -> LLMBudget:
    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    return await set_llm_budget(user_id=user.id, period=period, amount=amount, uow=uow)
