from contextlib import AsyncExitStack
from pathlib import Path
from typing import Annotated
from typing import Any

from pydantic import EmailStr
from pydantic import TypeAdapter

import typer

from museflow.application.inputs.enrich import EnrichmentEntryInput
from museflow.application.inputs.enrich import EnrichTracksConfigInput
from museflow.application.ports.progress import ProgressPort
from museflow.application.use_cases.track_enrich import EnrichTracksReport
from museflow.application.use_cases.track_enrich import EnrichTracksUseCase
from museflow.application.use_cases.user_get import get_user
from museflow.domain.enums import EnrichField
from museflow.domain.exceptions import TrackEnrichmentAbortedError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.adapters.common.llm.usage import LLMUsageMeter
from museflow.infrastructure.adapters.progress.rich import RichProgressAdapter
from museflow.infrastructure.entrypoints.cli.commands.enrich import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.options import VerboseOption
from museflow.infrastructure.entrypoints.cli.utils.display import has_rich_log_handler
from museflow.infrastructure.entrypoints.cli.utils.display import print_llm_usage
from museflow.infrastructure.entrypoints.cli.utils.files import read_yaml
from museflow.infrastructure.observability.loggers.setup import console_stderr

EnrichmentEntryInputsAdapter = TypeAdapter(list[EnrichmentEntryInput])


@app.command(
    "tracks",
    help="Enrich the tracks of a user with AI-inferred genre, mood, and locales (sung languages) metadata.",
)
def enrich_tracks_command(
    email: EmailOption,
    only_genre: Annotated[bool, typer.Option("--only-genre", help="Enrich genre tags only.")] = False,
    only_mood: Annotated[bool, typer.Option("--only-mood", help="Enrich mood labels only.")] = False,
    only_locale: Annotated[bool, typer.Option("--only-locale", help="Enrich locales (sung languages) only.")] = False,
    input_path: Annotated[
        Path | None,
        typer.Option(
            "--input",
            help="YAML file listing the tracks to enrich by fingerprint, as written by `enrich export` (e.g. a sample).",
        ),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Re-enrich tracks that already have the requested fields.")
    ] = False,
    batch_size: Annotated[
        int, typer.Option("--batch-size", help="Number of tracks per LLM request.")
    ] = EnrichTracksConfigInput.batch_size,
    model: Annotated[
        str | None,
        typer.Option(
            "--model",
            help="OpenRouter model id overriding the configured enricher model (e.g. google/gemini-3.1-flash-lite).",
        ),
    ] = None,
    verbose: VerboseOption = False,
    limit: Annotated[int | None, typer.Option("--limit", help="Maximum number of tracks to process.")] = None,
) -> None:
    data = read_yaml(input_path) if input_path is not None else None

    meter = LLMUsageMeter()
    try:
        with RichProgressAdapter(console=console_stderr, meter=meter, animated=has_rich_log_handler()) as progress:
            result = run_logic(
                enrich_tracks_logic(
                    email=email,
                    only_genre=only_genre,
                    only_mood=only_mood,
                    only_locale=only_locale,
                    data=data,
                    force=force,
                    batch_size=batch_size,
                    model=model,
                    limit=limit,
                    meter=meter,
                    progress=progress,
                )
            )
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except TrackEnrichmentAbortedError as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        if force:
            typer.secho("With --force, a new run starts over from the first track.", fg=typer.colors.YELLOW, err=True)
        else:
            typer.secho(
                "Run the command again to continue: tracks already enriched are skipped.",
                fg=typer.colors.YELLOW,
                err=True,
            )
        raise typer.Exit(code=1) from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    else:
        if result.not_found_count:
            typer.secho(
                f"{result.not_found_count} fingerprint(s) of the input match none of their tracks.",
                fg=typer.colors.YELLOW,
                err=True,
            )
        if result.enriched_count == 0 and result.error_count == 0:
            typer.secho("No tracks to enrich.", fg=typer.colors.YELLOW)
            return

        if result.enriched_count == 0:
            typer.secho(
                f"No track enriched: {result.error_count} batch(es) failed — check logs for details.",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(code=1)

        typer.secho(f"Enriched {result.enriched_count} track(s).", fg=typer.colors.GREEN)

        if result.error_count:
            typer.secho(f"{result.error_count} batch(es) failed — check logs for details.", fg=typer.colors.YELLOW)
    finally:
        print_llm_usage(meter, verbose=verbose)


async def enrich_tracks_logic(
    email: EmailStr,
    progress: ProgressPort,
    only_genre: bool = False,
    only_mood: bool = False,
    only_locale: bool = False,
    data: list[Any] | None = None,
    force: bool = False,
    batch_size: int = 200,
    model: str | None = None,
    limit: int | None = None,
    meter: LLMUsageMeter | None = None,
) -> EnrichTracksReport:
    selected = {
        f
        for f, flag in [
            (EnrichField.GENRE, only_genre),
            (EnrichField.MOOD, only_mood),
            (EnrichField.LOCALE, only_locale),
        ]
        if flag
    }
    fields = frozenset(selected) if selected else frozenset(EnrichField)

    fingerprints = None
    if data is not None:
        entries = EnrichmentEntryInputsAdapter.validate_python(data)
        fingerprints = list(dict.fromkeys(entry.fingerprint for entry in entries))

    config = EnrichTracksConfigInput(
        fields=fields,
        fingerprints=fingerprints,
        force=force,
        batch_size=batch_size,
        limit=limit,
    )

    async with AsyncExitStack() as stack:
        wiring = get_wiring()
        enricher = await stack.enter_async_context(wiring.build_enricher(model=model, meter=meter))

        uow = wiring.build_unit_of_work()

        user = await get_user(email=email, uow=uow)

        use_case = EnrichTracksUseCase(uow=uow, track_enricher=enricher, progress=progress)
        return await use_case.enrich(user.id, config)
