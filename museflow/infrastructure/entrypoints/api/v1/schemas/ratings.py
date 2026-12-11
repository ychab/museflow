from pydantic import BaseModel
from pydantic import Field

from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN


class TrackRatingRequest(BaseModel):
    score: int = Field(ge=TRACK_SCORE_MIN, le=TRACK_SCORE_MAX)


class TrackRatingsResetResponse(BaseModel):
    reset_count: int = Field(description="The tracks whose rating or rating skip was cleared")
