from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.inputs.enrich import EnrichmentEntryInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_enrichment_import import import_enrichment
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.infrastructure.adapters.database.models import TrackModel

from tests.integration.factories.models.track import TrackModelFactory


class TestImportEnrichmentUseCase:
    async def test__nominal(self, uow: UnitOfWorkPort, async_session_db: AsyncSession) -> None:
        track_db = await TrackModelFactory.create_async(genres=[], moods=[], locales=None)
        entries = [
            EnrichmentEntryInput(
                fingerprint=track_db.fingerprint,
                genres=[GenreTag.FOLK],
                moods=[MoodTag.MELANCHOLIC],
                locales=["fr"],
            ),
            EnrichmentEntryInput(fingerprint="unknown-fp", genres=[GenreTag.ROCK]),
        ]

        result = await import_enrichment(entries=entries, uow=uow)

        assert result.imported_count == 1
        assert result.not_found_count == 1

        stmt = select(TrackModel).where(TrackModel.id == track_db.id)
        updated = (await async_session_db.execute(stmt)).scalar_one()
        assert updated.genres == ["folk"]
        assert updated.moods == ["melancholic"]
        assert updated.locales == ["fr"]

    async def test__missing_tags__paid_ones_kept(self, uow: UnitOfWorkPort, async_session_db: AsyncSession) -> None:
        track_db = await TrackModelFactory.create_async(genres=["rock"], moods=["energetic"], locales=["en"])

        await import_enrichment(
            entries=[EnrichmentEntryInput(fingerprint=track_db.fingerprint, moods=[MoodTag.CHILL])],
            uow=uow,
        )

        stmt = select(TrackModel.genres, TrackModel.moods, TrackModel.locales).where(TrackModel.id == track_db.id)
        assert (await async_session_db.execute(stmt)).one() == (["rock"], ["chill"], ["en"])
