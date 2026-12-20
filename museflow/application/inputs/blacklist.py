from typing import Annotated

from pydantic import StringConstraints

from museflow.application.inputs.base import BaseInput
from museflow.application.types import Storable
from museflow.domain.const import TRACK_NAME_MAX_LENGTH

# A blank name would be blacklisted under an empty fingerprint, matching no track
type BlacklistName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TRACK_NAME_MAX_LENGTH), Storable
]


class BlacklistArtistEntryInput(BaseInput):
    artist_name: BlacklistName


class BlacklistTrackEntryInput(BaseInput):
    name: BlacklistName
    artist_name: BlacklistName


class BlacklistImportInput(BaseInput):
    """The blacklist file: `blacklist export` writes it, `blacklist import` reads it."""

    artists: list[BlacklistArtistEntryInput] = []
    tracks: list[BlacklistTrackEntryInput] = []
