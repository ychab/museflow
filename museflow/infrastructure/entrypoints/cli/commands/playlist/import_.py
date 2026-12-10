from pathlib import Path
from typing import Annotated
from typing import Any
from typing import Final

from pydantic import EmailStr
from pydantic import TypeAdapter

import typer

from museflow.application.inputs.playlist import PlaylistEntryInput
from museflow.application.use_cases.playlist_import import ImportPlaylistsResult
from museflow.application.use_cases.playlist_import import import_playlists
from museflow.application.use_cases.user_get import get_user
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.playlist import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.utils.files import read_yaml

PlaylistEntryInputsAdapter: Final[TypeAdapter[list[PlaylistEntryInput]]] = TypeAdapter(list[PlaylistEntryInput])


@app.command(
    "import",
    help="Import playlists and their tracks from a YAML file; those already there are skipped. Import the profiles first.",
)
def playlist_import_command(
    email: EmailOption,
    input_path: Annotated[Path, typer.Option("--input", help="Path to the input YAML file")],
) -> None:
    data = read_yaml(input_path)

    try:
        result = run_logic(playlist_import_logic(email=email, data=data))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    typer.secho(
        f"Imported {result.imported_count} playlist(s) ({result.skipped_count} already there), "
        f"recreated {result.tracks_created_count} missing track(s).",
        fg=typer.colors.GREEN,
    )


async def playlist_import_logic(email: EmailStr, data: Any) -> ImportPlaylistsResult:
    entries = PlaylistEntryInputsAdapter.validate_python(data)

    uow = get_wiring().build_unit_of_work()
    user = await get_user(email=email, uow=uow)

    return await import_playlists(user_id=user.id, entries=entries, uow=uow)
