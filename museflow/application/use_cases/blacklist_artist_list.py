from museflow.application.outputs.pagination import Page
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.blacklist import BlacklistedArtist
from museflow.domain.entities.user import User


async def get_blacklisted_artists(
    user: User,
    uow: UnitOfWorkPort,
    limit: int | None = None,
    offset: int = 0,
) -> Page[BlacklistedArtist]:
    async with uow:
        artists = await uow.blacklist.get_artists(user.id, limit=limit, offset=offset)
        total = await uow.blacklist.count_artists(user.id)

    return Page(items=artists, total=total, limit=limit, offset=offset)
