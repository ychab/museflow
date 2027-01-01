from contextlib import AsyncExitStack
from typing import Annotated

from pydantic import EmailStr

import typer
from rich.console import Console
from rich.panel import Panel

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistConfigInput
from museflow.application.ports.progress import ProgressPort
from museflow.application.use_cases.playlist_discovery_create import CreateDiscoveryPlaylistResult
from museflow.application.use_cases.playlist_discovery_create import CreateDiscoveryPlaylistUseCase
from museflow.application.use_cases.user_get import get_user
from museflow.domain.const import DISCOVERY_PLAYLIST_LIMIT_MAX
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import DiscoveryTrackNoNewError
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import TasteProfileStatusNotReadyError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.adapters.common.llm.usage import LLMUsageMeter
from museflow.infrastructure.adapters.progress.rich import RichProgressAdapter
from museflow.infrastructure.entrypoints.cli.commands.playlist import app
from museflow.infrastructure.entrypoints.cli.dependencies import get_wiring
from museflow.infrastructure.entrypoints.cli.dependencies import run_logic
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.options import VerboseOption
from museflow.infrastructure.entrypoints.cli.parsers import parse_playlist_prompt
from museflow.infrastructure.entrypoints.cli.parsers import parse_playlist_title
from museflow.infrastructure.entrypoints.cli.parsers import parse_taste_profile_name
from museflow.infrastructure.entrypoints.cli.utils.display import has_rich_log_handler
from museflow.infrastructure.entrypoints.cli.utils.display import print_llm_usage
from museflow.infrastructure.entrypoints.cli.utils.display import print_playlist_outcome
from museflow.infrastructure.observability.loggers.setup import console_stderr
from museflow.infrastructure.utils.playlist import build_discovery_playlist_config

console = Console()


@app.command("discover")
def playlist_discover_command(
    *,
    prompt: Annotated[
        str | None,
        typer.Argument(
            help="Optional freeform request for the advisor: genres, moods, a theme (e.g. 'lo-fi jazz and soul for focus')",
            parser=parse_playlist_prompt,
        ),
    ] = None,
    email: EmailOption,
    provider: Annotated[MusicProvider, typer.Option(help="The music provider to use")] = MusicProvider.SPOTIFY,
    name: Annotated[
        str | None,
        typer.Option(
            "--name", help="Taste profile name (defaults to the default profile)", parser=parse_taste_profile_name
        ),
    ] = None,
    focus: Annotated[
        DiscoveryFocus | None,
        typer.Option(
            "--focus", help="The discovery focus strategy (defaults to expansion without a prompt, none with one)"
        ),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option(
            "--model",
            help="OpenRouter model id overriding the configured advisor model (e.g. google/gemini-3.5-flash).",
        ),
    ] = None,
    title: Annotated[
        str | None,
        typer.Option(
            "--title", help="The playlist title. Default: the advisor's suggestion", parser=parse_playlist_title
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run", help="Discover tracks without creating a playlist (still searches the provider catalogue)"
        ),
    ] = False,
    verbose: VerboseOption = False,
    limit: Annotated[
        int,
        typer.Option(
            "--limit",
            help="Target number of tracks in the generated playlist",
            min=1,
            max=DISCOVERY_PLAYLIST_LIMIT_MAX,
        ),
    ] = CreateDiscoveryPlaylistConfigInput.playlist_limit,
) -> None:
    """Discover new tracks guided by your AI taste profile."""
    meter = LLMUsageMeter()
    try:
        with RichProgressAdapter(
            console=console_stderr, meter=meter, animated=has_rich_log_handler(), verbose=verbose
        ) as progress:
            result = run_logic(
                playlist_discover_logic(
                    email=email,
                    provider=provider,
                    model=model,
                    config=build_discovery_playlist_config(
                        prompt=prompt,
                        focus=focus,
                        profile_name=name,
                        title=title,
                        playlist_limit=limit,
                        dry_run=dry_run,
                    ),
                    meter=meter,
                    progress=progress,
                ),
            )
    except UserNotFoundError as e:
        raise typer.BadParameter(f"User not found with email: {email}") from e
    except ProviderAuthTokenNotFoundError as e:
        typer.secho(
            f"Auth token not found with email: {email}. Did you forget to connect?", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(code=1) from e
    except TasteProfileNotFoundError as e:
        typer.secho("No profile found. Run `museflow taste build --name <name>` first.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    except TasteProfileStatusNotReadyError as e:
        typer.secho(
            "Taste profile is still being built. Run `museflow taste build` to completion first.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1) from e
    except DiscoveryTrackNoNewError as e:
        typer.secho("No new tracks found after all attempts", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    except Exception as e:
        typer.secho(f"Error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    else:
        console.print(
            Panel(
                result.strategy.reasoning,
                title=result.strategy.strategy_label,
                title_align="left",
                border_style="blue",
            )
        )
        console.print()
        print_playlist_outcome(
            tracks=result.tracks,
            playlist=result.playlist,
            title=result.title,
            target=limit,
            hint="a broader prompt or another --focus usually finds more.",
        )
    finally:
        print_llm_usage(meter, verbose=verbose)


async def playlist_discover_logic(
    email: EmailStr,
    provider: MusicProvider,
    config: CreateDiscoveryPlaylistConfigInput,
    progress: ProgressPort,
    model: str | None = None,
    meter: LLMUsageMeter | None = None,
) -> CreateDiscoveryPlaylistResult:
    """Discovers new music guided by the user's taste profile and creates a playlist.

    Args:
        model: An OpenRouter model id overriding the configured advisor model.
        meter: Collects the tokens and cost of the advisor calls.

    Raises:
        UserNotFoundError: If the user with the given email is not found.
        ProviderAuthTokenNotFoundError: If the user's auth token for the provider is not found.
        TasteProfileNotFoundError: If no matching taste profile is found.
    """
    async with AsyncExitStack() as stack:
        wiring = get_wiring()
        uow = wiring.build_unit_of_work()

        user = await get_user(email=email, uow=uow)

        provider_library = await stack.enter_async_context(wiring.build_provider_library(provider, user=user, uow=uow))

        advisor = await stack.enter_async_context(wiring.build_advisor(model, meter=meter))

        use_case = CreateDiscoveryPlaylistUseCase(
            uow=uow,
            provider_library=provider_library,
            cover_cache=wiring.build_album_cover_cache(),
            advisor=advisor,
            progress=progress,
        )

        return await use_case.create_playlist(user=user, config=config)
