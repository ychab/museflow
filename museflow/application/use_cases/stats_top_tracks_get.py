import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import SortOrder
from museflow.domain.enums import TrackOrderBy
from museflow.domain.enums import TrackSortBy


async def get_top_tracks(
    user_id: uuid.UUID,
    score_min: int | None,
    score_max: int | None,
    sort: TrackSortBy,
    limit: int,
    uow: UnitOfWorkPort,
) -> list[UserTrack]:
    async with uow:
        tracks = await uow.tracks.get_list(
            user_id=user_id,
            min_score=score_min if score_min is not None else 0,
            max_score=score_max,
            order=[(TrackOrderBy(sort.value), SortOrder.DESC), (TrackOrderBy.ARTIST, SortOrder.ASC)],
            limit=limit,
        )

    return tracks
