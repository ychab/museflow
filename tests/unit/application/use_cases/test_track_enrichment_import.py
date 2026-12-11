from unittest import mock

from museflow.application.inputs.enrich import EnrichmentEntryInput
from museflow.application.use_cases.track_enrichment_import import import_enrichment
from museflow.domain.enums import GenreTag


class TestImportEnrichmentUseCase:
    async def test__fingerprint_not_found(
        self,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        mock_track_repository.get_catalog.return_value = []

        result = await import_enrichment(
            entries=[EnrichmentEntryInput(fingerprint="unknown-fp", genres=[GenreTag.ROCK])],
            uow=mock_uow,
        )

        assert result.imported_count == 0
        assert result.not_found_count == 1
        mock_track_repository.bulk_update.assert_not_awaited()
