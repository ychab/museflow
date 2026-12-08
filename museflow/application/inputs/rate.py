from typing import Annotated

from pydantic import BaseModel
from pydantic import Field

from museflow.domain.const import PROVIDER_ID_MAX_LENGTH
from museflow.domain.const import TRACK_ARTISTS_MAX
from museflow.domain.const import TRACK_FINGERPRINT_MAX_LENGTH
from museflow.domain.const import TRACK_NAME_MAX_LENGTH
from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource


class ProviderLinkEntryInput(BaseModel):
    provider: MusicProvider
    provider_id: str = Field(max_length=PROVIDER_ID_MAX_LENGTH)


class RatingEntryInput(BaseModel):
    fingerprint: str = Field(max_length=TRACK_FINGERPRINT_MAX_LENGTH)
    score: int | None = Field(default=None, ge=TRACK_SCORE_MIN, le=TRACK_SCORE_MAX)
    score_skipped: bool = False

    # What recreates the track when the library lacks it (e.g. a discovery never played, after a reset).
    # Optional: an entry without them only rates a track already in the library.
    name: str | None = Field(default=None, max_length=TRACK_NAME_MAX_LENGTH)
    # Stored as JSON, which no column bounds: this check is their only guard, as for the provider links
    artists: list[Annotated[str, Field(max_length=TRACK_NAME_MAX_LENGTH)]] = Field(
        default_factory=list, max_length=TRACK_ARTISTS_MAX
    )
    album_name: str | None = Field(default=None, max_length=TRACK_NAME_MAX_LENGTH)
    source: TrackSource = TrackSource.HISTORY
    # One link a provider at most, stored as JSON too
    provider_links: list[ProviderLinkEntryInput] = Field(default_factory=list, max_length=len(MusicProvider))
