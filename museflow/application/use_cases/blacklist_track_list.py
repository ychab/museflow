from museflow.application.outputs.pagination import Page
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.blacklist import BlacklistedTrack
from museflow.domain.entities.user import User


async def get_blacklisted_tracks(
    user: User,
    uow: UnitOfWorkPort,
    limit: int | None = None,
    offset: int = 0,
) -> Page[BlacklistedTrack]:
    async with uow:
        tracks = await uow.blacklist.get_tracks(user.id, limit=limit, offset=offset)
        total = await uow.blacklist.count_tracks(user.id)

    return Page(items=tracks, total=total, limit=limit, offset=offset)
