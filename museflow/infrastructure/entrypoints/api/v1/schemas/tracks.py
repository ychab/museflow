import uuid

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from museflow.domain.const import DISCOVERY_TRACK_SCORE_MAX
from museflow.domain.const import DISCOVERY_TRACK_SCORE_MIN
from museflow.domain.enums import MusicProvider


class TrackProviderLinkResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: MusicProvider
    provider_id: str = Field(description="The track's ID at the provider: a client opens it there to listen")


class TrackResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    artists: list[str]
    album_name: str | None
    played_count: int = Field(description="How many times the user played it, from the imported history")
    provider_links: list[TrackProviderLinkResponse]


class TrackRatingRequest(BaseModel):
    score: int = Field(ge=DISCOVERY_TRACK_SCORE_MIN, le=DISCOVERY_TRACK_SCORE_MAX)


class TrackRatingsResetResponse(BaseModel):
    reset_count: int = Field(description="The tracks whose rating was cleared")
