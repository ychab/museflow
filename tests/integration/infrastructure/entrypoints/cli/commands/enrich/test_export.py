from museflow.infrastructure.entrypoints.cli.commands.enrich.export import enrich_export_logic

from tests.integration.factories.models.track import TrackModelFactory


class TestEnrichExportLogic:
    async def test__nominal(self) -> None:
        enriched_db = await TrackModelFactory.create_async(
            genres=["rock", "indie-rock"],
            moods=["energetic"],
            locales=["fr", "en"],
        )
        await TrackModelFactory.create_async(genres=[], moods=[], locales=None)

        result = await enrich_export_logic()

        assert len(result) == 1
        assert result[0]["fingerprint"] == enriched_db.fingerprint
        assert result[0]["genres"] == ["rock", "indie-rock"]
        assert result[0]["moods"] == ["energetic"]
        assert result[0]["locales"] == ["fr", "en"]

    async def test__locales_only(self) -> None:
        instrumental_db = await TrackModelFactory.create_async(genres=[], moods=[], locales=[])

        result = await enrich_export_logic()

        assert len(result) == 1
        assert result[0]["fingerprint"] == instrumental_db.fingerprint
        assert result[0]["locales"] == []
