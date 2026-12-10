from unittest import mock

from museflow.application.inputs.rate import RatingEntryInput
from museflow.application.mappers.track import to_track_entry
from museflow.application.use_cases.track_ratings_import import import_ratings
from museflow.domain.entities.user import User

from tests.unit.factories.entities.track import UserTrackFactory


class TestImportRatingsUseCase:
    async def test__entry_with_no_score_and_not_skipped__is_ignored(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        user_track = UserTrackFactory.build(user_id=user.id)
        entry = RatingEntryInput(**to_track_entry(user_track).model_dump(), score=None, score_skipped=False)
        mock_track_repository.bulk_upsert.return_value = ({entry.fingerprint: user_track.id}, 0)

        result = await import_ratings(
            user_id=user.id,
            entries=[entry],
            uow=mock_uow,
        )

        mock_track_repository.skip.assert_not_awaited()
        mock_track_repository.rate.assert_not_awaited()
        assert result.skipped_count == 0
        assert result.imported_count == 0
