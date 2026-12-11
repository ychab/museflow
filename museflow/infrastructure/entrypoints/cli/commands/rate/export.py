from pathlib import Path
from typing import Annotated
from typing import Any

from pydantic import EmailStr

import typer

from museflow.application.mappers.track import to_track_entry_input
from museflow.application.use_cases.track_ratings_export import export_ratings
from museflow.application.use_cases.user_get import get_user
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.rate import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.utils.files import write_yaml


@app.command("export", help="Export track ratings to a YAML file.")
def rate_export_command(
    email: EmailOption,
    output: Annotated[Path, typer.Option(help="Path to the output YAML file")],
) -> None:
    try:
        data = run_logic(rate_export_logic(email=email))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    write_yaml(output, data)

    rated_count = sum(1 for entry in data if entry.get("score") is not None)
    rating_skipped_count = sum(1 for entry in data if entry.get("rating_skipped"))
    typer.secho(
        f"Exported {rated_count} rated track(s) and {rating_skipped_count} permanently skipped track(s) to {output}",
        fg=typer.colors.GREEN,
    )


async def rate_export_logic(email: EmailStr) -> list[dict[str, Any]]:
    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    ratings = await export_ratings(user_id=user.id, uow=uow)

    # The shape the import reads, so an export always imports back.
    result: list[dict[str, Any]] = [
        {**to_track_entry_input(user_track).model_dump(mode="json"), "score": user_track.score}
        for user_track in ratings.rated
    ]
    result += [
        {**to_track_entry_input(user_track).model_dump(mode="json"), "rating_skipped": True}
        for user_track in ratings.rating_skipped
    ]
    return result
