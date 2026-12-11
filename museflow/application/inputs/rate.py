from pydantic import Field

from museflow.application.inputs.track import TrackEntryInput
from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN


class RatingEntryInput(TrackEntryInput):
    score: int | None = Field(default=None, ge=TRACK_SCORE_MIN, le=TRACK_SCORE_MAX)
    rating_skipped: bool = False
