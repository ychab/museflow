from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_ratings_export import export_ratings
from museflow.domain.entities.user import User

from tests.integration.factories.models.track import UserTrackModelFactory


class TestExportRatingsUseCase:
    async def test__nominal(self, user: User, uow: UnitOfWorkPort) -> None:
        rated_db = await UserTrackModelFactory.create_async(user_id=user.id, score=7, rating_skipped=False)
        rating_skipped_db = await UserTrackModelFactory.create_async(user_id=user.id, score=None, rating_skipped=True)
        await UserTrackModelFactory.create_async(user_id=user.id, score=None, rating_skipped=False)

        result = await export_ratings(user_id=user.id, uow=uow)

        assert [track.id for track in result.rated] == [rated_db.id]
        assert [track.id for track in result.rating_skipped] == [rating_skipped_db.id]
