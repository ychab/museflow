from typing import Annotated

from pydantic import BaseModel
from pydantic import Field

from museflow.domain.const import FINGERPRINT_MAX_LENGTH
from museflow.domain.const import TRACK_NAME_MAX_LENGTH
from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.entities.track import ProviderLink
from museflow.domain.enums import TrackSource


class RatingEntryInput(BaseModel):
    fingerprint: str = Field(max_length=FINGERPRINT_MAX_LENGTH)
    score: int | None = Field(default=None, ge=TRACK_SCORE_MIN, le=TRACK_SCORE_MAX)
    score_skipped: bool = False

    # What recreates the track when the library lacks it (e.g. a discovery never played, after a reset).
    # Optional: an entry without them only rates a track already in the library.
    name: str | None = Field(default=None, max_length=TRACK_NAME_MAX_LENGTH)
    artists: list[Annotated[str, Field(max_length=TRACK_NAME_MAX_LENGTH)]] = []
    album_name: str | None = Field(default=None, max_length=TRACK_NAME_MAX_LENGTH)
    source: TrackSource = TrackSource.HISTORY
    provider_links: list[ProviderLink] = []
