import uuid

from museflow.application.outputs.playlist import PlaylistQualitySummary
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.enums import PlaylistQualityGroupBy


async def get_playlist_quality(
    user_id: uuid.UUID | None,
    group_by: list[PlaylistQualityGroupBy],
    uow: UnitOfWorkPort,
) -> PlaylistQualitySummary:
    async with uow:
        return await uow.playlists.get_quality(user_id=user_id, group_by=group_by)
