from typing import Annotated

from pydantic import Field

from museflow.application.inputs.base import BaseInput
from museflow.application.types import Storable
from museflow.domain.const import PROVIDER_ID_MAX_LENGTH
from museflow.domain.const import TRACK_ARTISTS_MAX
from museflow.domain.const import TRACK_FINGERPRINT_MAX_LENGTH
from museflow.domain.const import TRACK_NAME_MAX_LENGTH
from museflow.domain.const import TRACK_PROVIDER_LINKS_MAX
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource

TrackNameFilter = Annotated[str, Field(min_length=1, max_length=TRACK_NAME_MAX_LENGTH), Storable]


class ProviderLinkEntryInput(BaseInput):
    provider: MusicProvider
    provider_id: str = Field(max_length=PROVIDER_ID_MAX_LENGTH)


class TrackEntryInput(BaseInput):
    """What recreates an exported track in a library that lacks it."""

    fingerprint: str = Field(min_length=1, max_length=TRACK_FINGERPRINT_MAX_LENGTH)
    name: str = Field(min_length=1, max_length=TRACK_NAME_MAX_LENGTH)
    # Stored as JSON, which no column bounds: this check is their only guard, as for the provider links
    artists: list[Annotated[str, Field(max_length=TRACK_NAME_MAX_LENGTH)]] = Field(
        min_length=1, max_length=TRACK_ARTISTS_MAX
    )
    album_name: str | None = Field(default=None, max_length=TRACK_NAME_MAX_LENGTH)
    source: TrackSource
    provider_links: list[ProviderLinkEntryInput] = Field(min_length=1, max_length=TRACK_PROVIDER_LINKS_MAX)
