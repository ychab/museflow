import uuid
from dataclasses import dataclass

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.entities.track import UserTrack


@dataclass(frozen=True, kw_only=True)
class ExportRatingsResult:
    rated: list[UserTrack]
    skipped: list[UserTrack]


async def export_ratings(
    user_id: uuid.UUID,
    uow: UnitOfWorkPort,
) -> ExportRatingsResult:
    async with uow:
        rated = await uow.tracks.get_list(user_id=user_id, min_score=TRACK_SCORE_MIN)
        skipped = await uow.tracks.get_list(user_id=user_id, score_skipped_only=True)

    return ExportRatingsResult(rated=rated, skipped=skipped)
