from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.domain.entities.user import User
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.entrypoints.cli.commands.enrich.import_ import enrich_import_logic

from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory


class TestEnrichImportLogic:
    async def test__nominal(self, user: User, async_session_db: AsyncSession) -> None:
        track_db = await TrackModelFactory.create_async(genres=[], moods=[], locales=None)
        await UserTrackModelFactory.create_async(user_id=user.id, track_id=track_db.id)
        data = [
            {
                "fingerprint": track_db.fingerprint,
                # Unknown tags are dropped, not rejected.
                "genres": ["folk", "INVALID_GENRE", "indie-folk"],
                "moods": ["melancholic", "INVALID_MOOD"],
                "locales": ["fr", "en"],
            },
        ]

        result = await enrich_import_logic(email=user.email, data=data)

        assert result.imported_count == 1
        assert result.not_found_count == 0

        stmt = select(TrackModel).where(TrackModel.id == track_db.id)
        updated = (await async_session_db.execute(stmt)).scalar_one()
        assert updated.genres == ["folk", "indie-folk"]
        assert updated.moods == ["melancholic"]
        assert updated.locales == ["fr", "en"]

    async def test__reimport_overrides(self, user: User, async_session_db: AsyncSession) -> None:
        track_db = await TrackModelFactory.create_async(genres=["rock"], moods=["energetic"])
        await UserTrackModelFactory.create_async(user_id=user.id, track_id=track_db.id)

        await enrich_import_logic(
            email=user.email,
            data=[{"fingerprint": track_db.fingerprint, "genres": ["rock", "indie-rock"], "moods": []}],
        )
        await enrich_import_logic(
            email=user.email,
            data=[{"fingerprint": track_db.fingerprint, "genres": ["folk", "indie-folk"], "moods": ["chill"]}],
        )

        stmt = select(TrackModel).where(TrackModel.id == track_db.id)
        updated = (await async_session_db.execute(stmt)).scalar_one()
        assert updated.genres == ["folk", "indie-folk"]
        assert updated.moods == ["chill"]
