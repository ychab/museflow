import uuid
from typing import Final

from pydantic import BaseModel
from pydantic import Field

# Longer than any track: only keeps a nonsense value from being sent to the provider
PLAYBACK_POSITION_MAX_MS: Final[int] = 86_400_000


class PlaybackPlayRequest(BaseModel):
    track_id: uuid.UUID
    position_ms: int = Field(
        default=0, ge=0, le=PLAYBACK_POSITION_MAX_MS, description="Where in the track the playback starts"
    )


class PlaybackDurationResponse(BaseModel):
    duration_ms: int
