from typing import Annotated
from typing import Final

import typer

from museflow.domain.enums import Locale
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.cli.parsers import parse_email

_LOCALE_HELP: Final[str] = "Language of the user's emails and of the LLM prose"


def resolve_email(value: str | None) -> str:
    email = value or app_settings.CLI_DEFAULT_EMAIL
    if not email:
        raise typer.BadParameter("required, pass it or set MUSEFLOW_CLI_DEFAULT_EMAIL", param_hint="'--email'")

    return email


def resolve_payer_email(email: str | None, service: bool) -> str | None:
    """The user whose spend a command is about, None for the service: the default email then names no one."""
    if not service:
        return resolve_email(email)
    if email is not None:
        raise typer.BadParameter("--service is no user's: drop --email")

    return None


# The setting is validated on load: only the option needs the parser. No default of its own: the callback falls back on
# the setting, so the parameter stays a required `str` for a direct call.
EmailOption = Annotated[
    str,
    typer.Option(
        help="User email address [default: MUSEFLOW_CLI_DEFAULT_EMAIL]",
        parser=parse_email,
        callback=resolve_email,
        default_factory=lambda: None,
        show_default=False,
    ),
]

# Of a command that takes --service too: only its body, which sees both options, knows whether the setting applies
PayerEmailOption = Annotated[
    str | None,
    typer.Option(
        "--email",
        help="User email address [default: MUSEFLOW_CLI_DEFAULT_EMAIL, without --service]",
        parser=parse_email,
        show_default=False,
    ),
]

ServiceOption = Annotated[
    bool,
    typer.Option("--service", help="What the service pays itself (the enrichment), in place of a user"),
]

VerboseOption = Annotated[
    bool,
    typer.Option(
        "--verbose",
        help="Show the details of the run: the LLM usage per step and model, and the steps of each attempt if any.",
    ),
]

LocaleOption = Annotated[Locale, typer.Option(help=_LOCALE_HELP)]
# Of an update: None keeps the user's
LocaleUpdateOption = Annotated[Locale | None, typer.Option(help=_LOCALE_HELP)]
