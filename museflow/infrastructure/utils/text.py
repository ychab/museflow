from typing import Any

from museflow.domain.const import TRACK_NAME_MAX_LENGTH
from museflow.domain.utils.text import replace_unstorable_chars


def is_track_name_too_long(*names: str | None) -> bool:
    return any(name is not None and len(name) > TRACK_NAME_MAX_LENGTH for name in names)


def to_storable(data: Any) -> Any:
    """Replaces the characters PostgreSQL can't store by a space, in every text of a decoded JSON."""
    match data:
        case str():
            return replace_unstorable_chars(data)
        case list():
            return [to_storable(item) for item in data]
        case dict():
            return {to_storable(key): to_storable(value) for key, value in data.items()}
        case _:
            return data
