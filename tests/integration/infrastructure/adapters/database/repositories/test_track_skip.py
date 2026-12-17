from datetime import UTC
from datetime import datetime
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.ports.repositories.track_skip import TrackSkipRepository
from museflow.domain.entities.user import User
from museflow.domain.value_objects.track import TrackRejectionRule
from museflow.domain.value_objects.track import TrackSkip
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import TrackSkipModel

from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import TrackSkipModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory


class TestTrackSkipSQLRepository:
    @pytest.fixture
    async def tracks_db(self, user: User) -> dict[str, TrackModel]:
        """Skips: `often` 4 times over 3 days, `rejected` 3 times over 2 days, `twice` twice, `one_day` 3 times from
        00:30 to 23:30 UTC, `played` 3 times over 3 days but in the library, `other` 3 times by another user."""
        tracks_db = {
            name: await TrackModelFactory.create_async(fingerprint=f"{name}|artist")
            for name in ["often", "twice", "one_day", "played", "other", "rejected"]
        }
        skips = [
            ("often", datetime(2024, 1, 1, 10, tzinfo=UTC)),
            ("often", datetime(2024, 1, 1, 11, tzinfo=UTC)),
            ("often", datetime(2024, 1, 2, 10, tzinfo=UTC)),
            ("often", datetime(2024, 1, 3, 10, tzinfo=UTC)),
            ("twice", datetime(2024, 1, 1, 10, tzinfo=UTC)),
            ("twice", datetime(2024, 1, 2, 10, tzinfo=UTC)),
            ("one_day", datetime(2024, 1, 1, 0, 30, tzinfo=UTC)),
            ("one_day", datetime(2024, 1, 1, 12, tzinfo=UTC)),
            ("one_day", datetime(2024, 1, 1, 23, 30, tzinfo=UTC)),
            ("played", datetime(2024, 1, 1, 10, tzinfo=UTC)),
            ("played", datetime(2024, 1, 2, 10, tzinfo=UTC)),
            ("played", datetime(2024, 1, 3, 10, tzinfo=UTC)),
            ("rejected", datetime(2024, 1, 1, 10, tzinfo=UTC)),
            ("rejected", datetime(2024, 1, 2, 10, tzinfo=UTC)),
            ("rejected", datetime(2024, 1, 2, 11, tzinfo=UTC)),
        ]

        for name, skipped_at in skips:
            await TrackSkipModelFactory.create_async(
                user_id=user.id, track_id=tracks_db[name].id, skipped_at=skipped_at
            )

        await UserTrackModelFactory.create_async(user_id=user.id, track_id=tracks_db["played"].id)

        other_user_db = await UserModelFactory.create_async()
        for day in (1, 2, 3):
            await TrackSkipModelFactory.create_async(
                user_id=other_user_db.id, track_id=tracks_db["other"].id, skipped_at=datetime(2024, 1, day, tzinfo=UTC)
            )

        return tracks_db

    async def test__bulk_create__any_size__one_prepared_statement(
        self,
        user: User,
        tracks_db: dict[str, TrackModel],
        async_session_db: AsyncSession,
        track_skip_repository: TrackSkipRepository,
    ) -> None:
        start = datetime(2025, 1, 1, tzinfo=UTC)
        skips = [
            TrackSkip(user_id=user.id, track_id=tracks_db["often"].id, skipped_at=start + timedelta(hours=hour))
            for hour in range(6)
        ]

        created = [await track_skip_repository.bulk_create(skips[:size]) for size in (1, 3, 6)]

        # The skips already saved are skipped, and one SQL text serves every size, as for the plays
        assert created == [1, 2, 3]
        prepared = await async_session_db.scalar(
            text("SELECT count(*) FROM pg_prepared_statements WHERE statement LIKE :pattern"),
            {"pattern": "%INSERT INTO museflow_track_skip%ON CONFLICT%"},
        )
        assert prepared == 1

    async def test__get_rejections__nominal(
        self,
        user: User,
        tracks_db: dict[str, TrackModel],
        track_skip_repository: TrackSkipRepository,
    ) -> None:
        rejections = await track_skip_repository.get_rejections(user_id=user.id, rule=TrackRejectionRule())

        # Most skipped first: too few skips, a single day, a track of the library or another user's skips stay out
        assert [(rejection.track.id, rejection.skips, rejection.days) for rejection in rejections] == [
            (tracks_db["often"].id, 4, 3),
            (tracks_db["rejected"].id, 3, 2),
        ]

    async def test__get_rejections__rule(
        self,
        user: User,
        tracks_db: dict[str, TrackModel],
        track_skip_repository: TrackSkipRepository,
    ) -> None:
        rejections = await track_skip_repository.get_rejections(
            user_id=user.id, rule=TrackRejectionRule(min_skips=2, min_days=1)
        )

        # Ties on the skips: the most days first
        assert [rejection.track.id for rejection in rejections] == [
            tracks_db["often"].id,
            tracks_db["rejected"].id,
            tracks_db["one_day"].id,
            tracks_db["twice"].id,
        ]

    async def test__get_rejections__fingerprints__limit(
        self,
        user: User,
        tracks_db: dict[str, TrackModel],
        track_skip_repository: TrackSkipRepository,
    ) -> None:
        by_fingerprint = await track_skip_repository.get_rejections(
            user_id=user.id, rule=TrackRejectionRule(), fingerprints=["rejected|artist", "twice|artist"]
        )
        limited = await track_skip_repository.get_rejections(user_id=user.id, rule=TrackRejectionRule(), limit=1)

        assert [rejection.track.id for rejection in by_fingerprint] == [tracks_db["rejected"].id]
        assert [rejection.track.id for rejection in limited] == [tracks_db["often"].id]

    async def test__purge(
        self,
        user: User,
        tracks_db: dict[str, TrackModel],
        async_session_db: AsyncSession,
        track_skip_repository: TrackSkipRepository,
    ) -> None:
        await track_skip_repository.purge(user_id=user.id)

        # The other user's skips stay
        track_ids = await async_session_db.scalars(select(TrackSkipModel.track_id))
        assert list(track_ids) == [tracks_db["other"].id] * 3
