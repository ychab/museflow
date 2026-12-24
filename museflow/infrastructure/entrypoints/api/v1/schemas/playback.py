import uuid

from pydantic import BaseModel
from pydantic import NonNegativeInt


class PlaybackPlayRequest(BaseModel):
    track_id: uuid.UUID
    position_ms: NonNegativeInt = 0  # where in the track the playback starts


class PlaybackDurationResponse(BaseModel):
    duration_ms: int
