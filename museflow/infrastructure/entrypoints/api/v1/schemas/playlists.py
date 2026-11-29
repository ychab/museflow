import uuid
from datetime import datetime

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType


class PlaylistSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    type: PlaylistType
    provider: MusicProvider
    provider_id: str
    prompt: str | None
    focus: DiscoveryFocus | None
    created_at: datetime


class PlaylistTrackResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    artists: list[str]
    album_name: str | None
    score: int | None = Field(description="The user's rating; none while unrated")


class PlaylistResponse(PlaylistSummaryResponse):
    reasoning: str | None = Field(description="Why the LLM picked these tracks: discovery and exploration only")
    profile_id: uuid.UUID | None = Field(description="The taste profile a discovery was built from")
    tracks: list[PlaylistTrackResponse] = Field(description="In the playlist's order")
