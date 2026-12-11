import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.value_objects.track import TrackRejection
from museflow.domain.value_objects.track import TrackRejectionRule


async def get_track_rejections(user_id: uuid.UUID, limit: int | None, uow: UnitOfWorkPort) -> list[TrackRejection]:
    async with uow:
        rejections = await uow.track_skips.get_rejections(user_id=user_id, rule=TrackRejectionRule(), limit=limit)

    return rejections
