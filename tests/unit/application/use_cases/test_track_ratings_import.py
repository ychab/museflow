from unittest import mock

from museflow.application.inputs.rate import RatingEntryInput
from museflow.application.inputs.track import ProviderLinkEntryInput
from museflow.application.use_cases.track_ratings_import import import_ratings
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource

from tests.unit.factories.entities.track import UserTrackFactory


class TestImportRatingsUseCase:
    async def test__entry_with_no_score_and_not_rating_skipped__is_ignored(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        entry = RatingEntryInput(
            fingerprint="fictional-fp",
            name="Fictional Song",
            artists=["Fictional Artist"],
            source=TrackSource.HISTORY,
            provider_links=[ProviderLinkEntryInput(provider=MusicProvider.SPOTIFY, provider_id="fictional-id")],
            score=None,
            rating_skipped=False,
        )
        mock_track_repository.bulk_upsert.return_value = (
            {entry.fingerprint: UserTrackFactory.build(user_id=user.id)},
            0,
        )

        result = await import_ratings(
            user_id=user.id,
            entries=[entry],
            uow=mock_uow,
        )

        mock_track_repository.skip_rating.assert_not_awaited()
        mock_track_repository.rate.assert_not_awaited()
        assert result.rating_skipped_count == 0
        assert result.imported_count == 0
