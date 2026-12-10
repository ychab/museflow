from museflow.domain.entities.user import User
from museflow.domain.enums import TrackSortBy
from museflow.infrastructure.entrypoints.cli.commands.stats.tracks import stats_tracks_logic

from tests.integration.factories.models.track import UserTrackModelFactory


class TestStatsTracksLogic:
    async def test__nominal(self, user: User) -> None:
        track_a = await UserTrackModelFactory.create_async(user_id=user.id, artists=["Artist A"], score=8)
        track_b = await UserTrackModelFactory.create_async(user_id=user.id, artists=["Artist A"], score=6)
        track_c = await UserTrackModelFactory.create_async(user_id=user.id, artists=["Artist B"], score=10)

        result = await stats_tracks_logic(
            email=user.email, limit=20, score_min=None, score_max=None, sort=TrackSortBy.SCORE
        )

        assert len(result) == 3
        # Tracks ordered by score DESC
        assert result[0].id == track_c.id
        assert result[1].id == track_a.id
        assert result[2].id == track_b.id
