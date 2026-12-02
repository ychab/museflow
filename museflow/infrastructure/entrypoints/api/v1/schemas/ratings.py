from pydantic import BaseModel
from pydantic import Field

from museflow.domain.const import DISCOVERY_TRACK_SCORE_MAX
from museflow.domain.const import DISCOVERY_TRACK_SCORE_MIN


class TrackRatingRequest(BaseModel):
    score: int = Field(ge=DISCOVERY_TRACK_SCORE_MIN, le=DISCOVERY_TRACK_SCORE_MAX)


class TrackRatingsResetResponse(BaseModel):
    reset_count: int = Field(description="The tracks whose rating was cleared")
