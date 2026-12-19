from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.domain.entities.user import User
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models.llm import LLMUsageModel
from museflow.infrastructure.adapters.progress.rich import RichProgressAdapter
from museflow.infrastructure.entrypoints.cli.commands.enrich.tracks import enrich_tracks_logic

from tests.integration.factories.models.track import UserTrackModelFactory


@pytest.mark.wiremock("openrouter")
@pytest.mark.usefixtures("openrouter_settings_wiremock")
class TestEnrichTracksLogic:
    async def test__nominal(self, async_session_db: AsyncSession, user: User, progress: RichProgressAdapter) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id)

        result = await enrich_tracks_logic(email=user.email, progress=progress)

        assert (result.enriched_count, result.error_count) == (1, 0)
        assert (await async_session_db.execute(select(TrackModel.genres))).scalar_one() == ["folk", "indie-folk"]
        assert (await async_session_db.execute(select(LLMUsageModel.user_id))).scalar_one() == user.id
