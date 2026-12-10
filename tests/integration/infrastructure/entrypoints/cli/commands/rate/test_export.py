from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.cli.commands.rate.export import rate_export_logic

from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory


class TestRateExportLogic:
    async def test__nominal(self, user: User) -> None:
        track_db = await TrackModelFactory.create_async()
        rated_db = await UserTrackModelFactory.create_async(user_id=user.id, track_id=track_db.id, score=7)
        await UserTrackModelFactory.create_async(user_id=user.id, score=None)

        result = await rate_export_logic(email=user.email)

        assert result == [
            {
                "fingerprint": track_db.fingerprint,
                "name": track_db.name,
                "artists": track_db.artists,
                "album_name": track_db.album_name,
                "source": rated_db.source,
                "provider_links": track_db.provider_links,
                "score": 7,
            }
        ]
