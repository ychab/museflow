from pydantic import Field

from museflow.application.inputs.base import BaseInput
from museflow.domain.const import TRACK_NAME_MAX_LENGTH


class BlacklistArtistEntryInput(BaseInput):
    artist_name: str = Field(min_length=1, max_length=TRACK_NAME_MAX_LENGTH)


class BlacklistTrackEntryInput(BaseInput):
    name: str = Field(min_length=1, max_length=TRACK_NAME_MAX_LENGTH)
    artist_name: str = Field(min_length=1, max_length=TRACK_NAME_MAX_LENGTH)


class BlacklistImportInput(BaseInput):
    """The blacklist file: `blacklist export` writes it, `blacklist import` reads it."""

    artists: list[BlacklistArtistEntryInput] = []
    tracks: list[BlacklistTrackEntryInput] = []
