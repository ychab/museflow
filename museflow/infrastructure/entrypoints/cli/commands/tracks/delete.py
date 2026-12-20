import uuid
from dataclasses import dataclass
from typing import Annotated

from pydantic import EmailStr

import typer

from museflow.application.use_cases.track_delete import DeleteTracksUseCase
from museflow.application.use_cases.user_get import get_user
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import SourceFilter
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import UserNotFoundError
from museflow.domain.mappers.track import to_track_source
from museflow.infrastructure.entrypoints.cli.commands.tracks import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.parsers import parse_track_name_filter


@dataclass(frozen=True, kw_only=True)
class TracksDeleteResult:
    no_tracks: bool = False
    deleted_count: int = 0


@app.command("delete", help="Delete one track by its ID, or the tracks matching the given filters.")
def tracks_delete_command(
    email: EmailOption,
    track_id: Annotated[
        uuid.UUID | None, typer.Option("--id", help="The ID of the one track to delete, as the API gives it")
    ] = None,
    artist: Annotated[
        str | None,
        typer.Option(
            "--artist",
            help="Filter by a part of the primary artist name (case-insensitive)",
            parser=parse_track_name_filter,
        ),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option(
            "--name", help="Filter by a part of the track name (case-insensitive)", parser=parse_track_name_filter
        ),
    ] = None,
    source: Annotated[SourceFilter, typer.Option("--source", help="Filter by track source")] = SourceFilter.ALL,
    provider: Annotated[
        MusicProvider | None,
        typer.Option("--provider", help="Filter by music provider: only the tracks linked to it"),
    ] = None,
    purge: Annotated[
        bool, typer.Option("--purge", help="Delete all tracks, or only those matching --source/--provider")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip confirmation prompt")] = False,
) -> None:
    if not purge and not artist and not name and track_id is None:
        raise typer.BadParameter("Provide --id, --artist or --name, or use --purge to delete all tracks.")
    if track_id is not None and (artist or name or source != SourceFilter.ALL or purge):
        raise typer.BadParameter(
            "--id deletes one track: it can't be combined with --artist, --name, --source or --purge."
        )
    if purge and (artist or name):
        raise typer.BadParameter("--purge deletes all tracks: it can't be combined with --artist or --name.")

    try:
        result = run_logic(
            tracks_delete_logic(
                email=email,
                artist=artist,
                name=name,
                source=to_track_source(source),
                provider=provider,
                track_id=track_id,
                purge=purge,
                yes=yes,
            )
        )
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    # A declined prompt: Typer prints "Aborted.", where the catch-all below would print an empty error.
    except typer.Abort:
        raise
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if result.no_tracks:
        typer.secho("No tracks found matching the filters.", fg=typer.colors.YELLOW)
        return

    typer.secho(f"Deleted {result.deleted_count} track(s) of {email}.", fg=typer.colors.GREEN)


async def tracks_delete_logic(
    email: EmailStr,
    artist: str | None,
    name: str | None,
    source: TrackSource | None,
    provider: MusicProvider | None,
    track_id: uuid.UUID | None = None,
    purge: bool = False,
    yes: bool = False,
) -> TracksDeleteResult:
    uow = get_wiring().build_unit_of_work()

    user = await get_user(email=email, uow=uow)

    use_case = DeleteTracksUseCase(user_id=user.id, provider=provider, uow=uow)
    tracks = await use_case.find(artist=artist, name=name, source=source, user_track_id=track_id)

    count = len(tracks)
    if count == 0:
        return TracksDeleteResult(no_tracks=True)

    # The filters match a part of the name and of the artist: the user sees what they caught before confirming
    if not purge:
        for user_track in tracks:
            typer.echo(f"  {user_track.track.name} - {user_track.track.primary_artist}")

    # The confirmation waits for the user: keep it out of any block.
    if not yes:
        typer.confirm(
            typer.style(f"About to delete {count} track(s) of {email}. Continue?", fg=typer.colors.YELLOW), abort=True
        )

    if purge and source is None:
        deleted = await use_case.purge()
    else:
        deleted = await use_case.delete(user_track_ids=[user_track.id for user_track in tracks])

    return TracksDeleteResult(deleted_count=deleted)
