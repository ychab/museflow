from datetime import UTC
from datetime import datetime

from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.cli.commands.tracks.rejected import tracks_rejected_logic

from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import TrackSkipModelFactory


class TestTracksRejectedLogic:
    async def test__nominal(self, user: User) -> None:
        track_db = await TrackModelFactory.create_async()
        for day in (1, 2, 3):
            await TrackSkipModelFactory.create_async(
                user_id=user.id, track_id=track_db.id, skipped_at=datetime(2024, 1, day, tzinfo=UTC)
            )

        rejections = await tracks_rejected_logic(email=user.email, limit=None)

        assert [(rejection.track.id, rejection.skips, rejection.days) for rejection in rejections] == [
            (track_db.id, 3, 3)
        ]
