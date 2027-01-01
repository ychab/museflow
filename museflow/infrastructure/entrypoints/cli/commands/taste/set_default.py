from typing import Annotated

from pydantic import EmailStr

import typer

from museflow.application.use_cases.taste_profile_default_set import set_taste_profile_default
from museflow.application.use_cases.user_get import get_user
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.taste import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.parsers import parse_taste_profile_name


@app.command("set-default", help="Choose the taste profile that guides a discovery naming none.")
def taste_set_default_command(
    email: EmailOption,
    name: Annotated[str, typer.Option(help="Profile name (unique per user)", parser=parse_taste_profile_name)],
) -> None:
    try:
        run_logic(taste_set_default_logic(email=email, name=name))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except TasteProfileNotFoundError as e:
        raise typer.BadParameter(f"Taste profile not found with name: {name}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    typer.secho(f"Taste profile '{name}' is now the default of {email}.", fg=typer.colors.GREEN)


async def taste_set_default_logic(email: EmailStr, name: str) -> None:
    uow = get_wiring().build_unit_of_work()

    user = await get_user(email=email, uow=uow)

    await set_taste_profile_default(user_id=user.id, name=name, uow=uow)
