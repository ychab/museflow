from museflow.application.outputs.pagination import Page
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.blacklist_track_list import get_blacklisted_tracks
from museflow.domain.entities.user import User

from tests.integration.factories.models.blacklist import BlacklistedTrackModelFactory


class TestGetBlacklistedTracksUseCase:
    async def test__empty(
        self,
        uow: UnitOfWorkPort,
        user: User,
    ) -> None:
        result = await get_blacklisted_tracks(user=user, uow=uow)

        assert result == Page(items=[], total=0, limit=None, offset=0)

    async def test__page(
        self,
        uow: UnitOfWorkPort,
        user: User,
    ) -> None:
        tracks_db = [await BlacklistedTrackModelFactory.create_async(user_id=user.id) for _ in range(3)]

        result = await get_blacklisted_tracks(user=user, uow=uow, limit=1, offset=1)

        # The newest first: the second page of one holds the middle track; the total counts every page
        assert [track.id for track in result.items] == [tracks_db[1].id]
        assert result.total == 3
        assert (result.limit, result.offset) == (1, 1)
