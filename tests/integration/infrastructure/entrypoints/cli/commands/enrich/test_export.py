from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.cli.commands.enrich.export import enrich_export_logic

from tests.integration.factories.models.track import UserTrackModelFactory


class TestEnrichExportLogic:
    async def test__nominal(self, user: User) -> None:
        enriched_db = await UserTrackModelFactory.create_async(
            user_id=user.id,
            genres=["rock", "indie-rock"],
            moods=["energetic"],
            locales=["fr", "en"],
        )
        await UserTrackModelFactory.create_async(user_id=user.id, genres=[], moods=[], locales=None)

        result = await enrich_export_logic(email=user.email)

        assert len(result) == 1
        assert result[0]["fingerprint"] == enriched_db.fingerprint
        assert result[0]["genres"] == ["rock", "indie-rock"]
        assert result[0]["moods"] == ["energetic"]
        assert result[0]["locales"] == ["fr", "en"]

    async def test__locales_only(self, user: User) -> None:
        instrumental_db = await UserTrackModelFactory.create_async(user_id=user.id, genres=[], moods=[], locales=[])

        result = await enrich_export_logic(email=user.email)

        assert len(result) == 1
        assert result[0]["fingerprint"] == instrumental_db.fingerprint
        assert result[0]["locales"] == []
