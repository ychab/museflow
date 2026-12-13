import uuid
from datetime import datetime

from pydantic import BaseModel
from pydantic import Field

from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackProviderLinkResponse


class PlaylistSummaryResponse(BaseModel):
    id: uuid.UUID
    name: str
    type: PlaylistType
    provider: MusicProvider
    provider_id: str
    url: str = Field(description="The playlist's page at the provider")
    prompt: str | None
    focus: DiscoveryFocus | None
    created_at: datetime


class PlaylistTrackResponse(BaseModel):
    id: uuid.UUID
    name: str
    artists: list[str]
    album_name: str | None
    score: int | None = Field(description="The user's rating; none while unrated")
    provider_links: list[TrackProviderLinkResponse]


class PlaylistResponse(PlaylistSummaryResponse):
    reasoning: str | None = Field(description="Why the LLM picked these tracks: discovery and exploration only")
    profile_id: uuid.UUID | None = Field(description="The taste profile a discovery was built from")
    profile_name: str | None = Field(description="The name of that taste profile, which its routes take")
    tracks: list[PlaylistTrackResponse] = Field(description="In the playlist's order")
