import uuid
from typing import Final

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from museflow.domain.enums import MusicProvider

# Bounds the body: a client deleting more sends several requests
TRACK_BATCH_DELETE_MAX: Final[int] = 500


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
    score: int | None = Field(description="The user's rating; null while unrated")
    provider_links: list[TrackProviderLinkResponse]


class TrackBatchDeleteRequest(BaseModel):
    provider: MusicProvider = Field(
        description="The provider to unlink from the tracks: a track still linked to another one is kept"
    )
    track_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=TRACK_BATCH_DELETE_MAX,
        description="The tracks to delete; the IDs of tracks the user doesn't have are ignored",
    )


class TrackBatchDeleteResponse(BaseModel):
    deleted_count: int = Field(description="The tracks deleted, which the IDs of unknown tracks don't count")
