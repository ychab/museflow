import uuid
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from museflow.application.use_cases.playlist_get import get_playlist
from museflow.application.use_cases.user_get import get_user
from museflow.domain.entities.playlist import Playlist
from museflow.domain.exceptions import PlaylistNotFoundError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.playlist import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption

console = Console()


@app.command("view")
def playlist_view_command(
    playlist_id: Annotated[uuid.UUID, typer.Argument(help="Playlist ID")],
    email: EmailOption,
) -> None:
    """View a playlist with its tracks and ratings."""
    try:
        playlist = run_logic(playlist_view_logic(email=email, playlist_id=playlist_id))
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except PlaylistNotFoundError as e:
        typer.secho(f"Playlist {playlist_id} not found.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    console.print(
        Panel(
            playlist.reasoning or "—",
            title=f"{escape(playlist.title)} ({playlist.type.value})",
            border_style="blue",
        )
    )

    track_table = Table(title="Tracks")
    track_table.add_column("#", justify="right", style="dim")
    track_table.add_column("ID", style="dim", no_wrap=True)
    track_table.add_column("Artist(s)")
    track_table.add_column("Track")
    track_table.add_column("Score", justify="center")
    for i, user_track in enumerate(playlist.tracks, start=1):
        track_table.add_row(
            str(i),
            str(user_track.id),
            ", ".join(user_track.track.artists),
            user_track.track.name,
            str(user_track.score) if user_track.score is not None else "—",
        )
    console.print(track_table)


async def playlist_view_logic(email: str, playlist_id: uuid.UUID) -> Playlist:
    uow = get_wiring().build_unit_of_work()

    user = await get_user(email=email, uow=uow)

    return await get_playlist(user=user, playlist_id=playlist_id, uow=uow)
