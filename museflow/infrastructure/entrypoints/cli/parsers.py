import re
from datetime import date
from decimal import Decimal
from decimal import InvalidOperation
from typing import Annotated
from typing import Final
from typing import get_args

from pydantic import EmailStr
from pydantic import TypeAdapter
from pydantic import ValidationError
from pydantic.fields import FieldInfo

import typer

from museflow.application.inputs.blacklist import BlacklistName
from museflow.application.inputs.playlist import PlaylistPrompt
from museflow.application.inputs.playlist import PlaylistTitle
from museflow.application.inputs.taste import TasteProfileTitle
from museflow.application.inputs.track import TrackNameFilter
from museflow.application.inputs.user import UserCreateInput
from museflow.domain.const import TASTE_PROFILE_NAME_PATTERN
from museflow.domain.types import LocaleCode
from museflow.domain.utils.text import validate_locale
from museflow.infrastructure.types import LogHandler

password_field_info: Final[FieldInfo] = UserCreateInput.model_fields["password"]

EmailAdapter: Final[TypeAdapter[str]] = TypeAdapter(EmailStr)
BlacklistNameAdapter: Final[TypeAdapter[str]] = TypeAdapter(BlacklistName)
PlaylistPromptAdapter: Final[TypeAdapter[str]] = TypeAdapter(PlaylistPrompt)
PlaylistTitleAdapter: Final[TypeAdapter[str]] = TypeAdapter(PlaylistTitle)
TasteProfileTitleAdapter: Final[TypeAdapter[str]] = TypeAdapter(TasteProfileTitle)
TrackNameFilterAdapter: Final[TypeAdapter[str]] = TypeAdapter(TrackNameFilter)
PasswordAdapter: Final[TypeAdapter[str]] = TypeAdapter(Annotated[str, password_field_info])


def parse_password(value: str) -> str:
    try:
        PasswordAdapter.validate_python(value)
    except ValidationError as e:
        raise typer.BadParameter(e.errors()[0]["msg"]) from e

    return value


def parse_email(value: str) -> str:
    try:
        EmailAdapter.validate_python(value)
    except ValidationError as e:
        raise typer.BadParameter(e.errors()[0]["msg"]) from e

    return value


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as e:
        raise typer.BadParameter(f"Date must be in YYYY-MM-DD format, got '{value}'") from e


def parse_amount(value: str) -> Decimal:
    try:
        amount = Decimal(value)
    except InvalidOperation as e:
        raise typer.BadParameter(f"Amount must be a number, got '{value}'") from e

    if not amount.is_finite() or amount < 0:
        raise typer.BadParameter(f"Amount must be 0 or more, got '{value}'")

    return amount


def parse_locale(value: str) -> LocaleCode:
    locale = validate_locale(value)
    if locale is None:
        raise typer.BadParameter(f"Locale must be a 2-letter ISO 639-1 code, got '{value}'")

    return locale


def parse_taste_profile_name(value: str) -> str:
    if not re.fullmatch(TASTE_PROFILE_NAME_PATTERN, value):
        raise typer.BadParameter("letters, digits, '-' and '_' only, 64 at most")

    return value


def parse_blacklist_name(value: str) -> str:
    return _parse_text(BlacklistNameAdapter, value)


def parse_track_name_filter(value: str) -> str:
    return _parse_text(TrackNameFilterAdapter, value)


def parse_playlist_prompt(value: str) -> str:
    return _parse_text(PlaylistPromptAdapter, value)


def parse_playlist_title(value: str) -> str:
    return _parse_text(PlaylistTitleAdapter, value)


def parse_taste_profile_title(value: str) -> str:
    return _parse_text(TasteProfileTitleAdapter, value)


def parse_log_handlers(values: list[str]) -> list[str]:
    for value in values:
        if value not in get_args(LogHandler):
            raise typer.BadParameter(f"Invalid handler: '{values}'. Allowed: {', '.join(get_args(LogHandler))}")

    return values


def validate_score_range(score_min: int | None, score_max: int | None) -> None:
    if score_min is not None and score_max is not None and score_min > score_max:
        raise typer.BadParameter("--score-min cannot be greater than --score-max")


def _parse_text(adapter: TypeAdapter[str], value: str) -> str:
    try:
        return adapter.validate_python(value)
    except ValidationError as e:
        raise typer.BadParameter(e.errors()[0]["msg"]) from e
