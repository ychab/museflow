from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_enrichment_export import export_enrichment

from tests.integration.factories.models.track import TrackModelFactory


class TestExportEnrichmentUseCase:
    async def test__nominal(self, uow: UnitOfWorkPort) -> None:
        enriched_db = await TrackModelFactory.create_async(
            genres=["rock"],
            moods=["energetic"],
            locales=["en"],
        )
        instrumental_db = await TrackModelFactory.create_async(genres=[], moods=[], locales=[])
        await TrackModelFactory.create_async(genres=[], moods=[], locales=None)

        result = await export_enrichment(uow=uow)

        assert {track.id for track in result} == {enriched_db.id, instrumental_db.id}
