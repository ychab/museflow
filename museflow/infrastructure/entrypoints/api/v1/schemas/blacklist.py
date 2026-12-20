import uuid
from datetime import datetime

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from museflow.application.inputs.blacklist import BlacklistName


class BlacklistedArtistResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(description="The ID to remove it with")
    artist_name: str
    created_at: datetime


class BlacklistedTrackResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(description="The ID to remove it with")
    name: str
    artist_name: str = Field(description="The track's primary artist")
    created_at: datetime


class BlacklistArtistCreateRequest(BaseModel):
    artist_name: BlacklistName


class BlacklistTrackCreateRequest(BaseModel):
    name: BlacklistName
    artist_name: BlacklistName = Field(description="The track's primary artist")


class BlacklistPurgeResponse(BaseModel):
    deleted_count: int = Field(description="The artists and tracks removed")
