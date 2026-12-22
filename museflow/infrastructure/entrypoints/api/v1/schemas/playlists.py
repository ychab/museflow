import uuid
from datetime import datetime
from typing import Self

from pydantic import BaseModel
from pydantic import Field
from pydantic import model_validator

from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import Verdict
from museflow.domain.enums import VerdictReason
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackProviderLinkResponse


class PlaylistSummaryResponse(BaseModel):
    id: uuid.UUID
    title: str
    type: PlaylistType
    provider: MusicProvider
    provider_id: str
    url: str = Field(description="The playlist's page at the provider")
    cover_provider_id: str | None = Field(
        description="The provider's ID of its first track, whose album cover shows the playlist: ask "
        "`GET /api/v1/tracks/covers` for it. None when the playlist is empty, or that track has no link at this provider"
    )
    dominant_genre: GenreTag | None = Field(
        description="The broad genre most of its tracks share, set at its creation; none when none had one"
    )
    prompt: str | None
    focus: DiscoveryFocus | None
    verdict: Verdict | None = Field(description="What the user thinks of it; none while not given")
    verdict_reason: VerdictReason | None = Field(description="Why the verdict is down, when the user said it")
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


class PlaylistVerdictRequest(BaseModel):
    verdict: Verdict
    reason: VerdictReason | None = Field(default=None, description="Why the verdict is down, optional")

    @model_validator(mode="after")
    def _check_reason(self) -> Self:
        if self.reason is not None and self.verdict != Verdict.DOWN:
            raise ValueError("Only a verdict down takes a reason")
        return self
