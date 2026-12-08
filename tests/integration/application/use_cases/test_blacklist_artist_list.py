from museflow.application.outputs.pagination import Page
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.blacklist_artist_list import get_blacklisted_artists
from museflow.domain.entities.user import User

from tests.integration.factories.models.blacklist import BlacklistedArtistModelFactory


class TestGetBlacklistedArtistsUseCase:
    async def test__empty(
        self,
        uow: UnitOfWorkPort,
        user: User,
    ) -> None:
        result = await get_blacklisted_artists(user=user, uow=uow)

        assert result == Page(items=[], total=0, limit=None, offset=0)

    async def test__page(
        self,
        uow: UnitOfWorkPort,
        user: User,
    ) -> None:
        artists_db = [await BlacklistedArtistModelFactory.create_async(user_id=user.id) for _ in range(3)]

        result = await get_blacklisted_artists(user=user, uow=uow, limit=1, offset=1)

        # The newest first: the second page of one holds the middle artist; the total counts every page
        assert [artist.id for artist in result.items] == [artists_db[1].id]
        assert result.total == 3
        assert (result.limit, result.offset) == (1, 1)
