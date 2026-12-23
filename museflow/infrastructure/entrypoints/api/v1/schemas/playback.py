import uuid

from pydantic import BaseModel
from pydantic import Field

from museflow.domain.enums import MusicProvider


class PlaybackPlayRequest(BaseModel):
    provider: MusicProvider = Field(description="The provider whose active device plays the track")
    track_id: uuid.UUID


class PlaybackPauseRequest(BaseModel):
    provider: MusicProvider = Field(description="The provider whose active device is paused")
