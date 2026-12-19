import asyncio
import logging
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest
from opentelemetry.sdk.metrics.export import NumberDataPoint

from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.entrypoints.worker.tasks.track import enrich
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import track_enrich_task
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import track_enrich_work
from museflow.infrastructure.settings.app import app_settings

from tests.conftest import MetricsCollector
from tests.integration.factories.models.llm import LLMUsageModelFactory
from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker


@pytest.mark.wiremock("openrouter")
class TestTrackEnrichTask:
    async def test__nominal(self, worker: CeleryWorker, async_session_trans: AsyncSession) -> None:
        user_track_db = await UserTrackModelFactory.create_async(genres=[], moods=[], played_count=1)

        track_enrich_task.apply_async()

        assert await self._wait_for_genres(async_session_trans, user_track_db.track_id) == ["folk", "indie-folk"]

    async def _wait_for_genres(self, session: AsyncSession, track_id: uuid.UUID) -> list[str]:
        """Polls the track the worker enriches until it has genres."""
        stmt = select(TrackModel.genres).where(TrackModel.id == track_id).execution_options(populate_existing=True)

        async with asyncio.timeout(30):
            while not (genres := (await session.execute(stmt)).scalar_one()):
                await session.commit()  # a new snapshot for the next read
                await asyncio.sleep(0.2)

        return genres


@pytest.mark.usefixtures("worker_wiring", "openrouter_settings_wiremock")
class TestTrackEnrichWork:
    @pytest.mark.wiremock("openrouter")
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        collect_metrics: MetricsCollector,
    ) -> None:
        monkeypatch.setattr(app_settings, "ENRICH_MAX_TRACKS_PER_LISTENER", 1)
        user_track_db = await UserTrackModelFactory.create_async(genres=[], moods=[], played_count=1)
        # No listener: never among a listener's most played
        orphan_db = await TrackModelFactory.create_async(genres=[], moods=[])

        with caplog.at_level(logging.INFO):
            await track_enrich_work()

        genres = dict((await async_session_db.execute(select(TrackModel.id, TrackModel.genres))).all())
        assert genres == {user_track_db.track_id: ["folk", "indie-folk"], orphan_db.id: []}
        assert "Scheduled enrichment: 1 track(s) enriched, 0 batch(es) failed" in caplog.messages

        points = collect_metrics()
        [run] = points["museflow.enrichment.runs"]
        assert isinstance(run, NumberDataPoint)
        assert run.value == 1
        assert run.attributes == {"museflow.enrichment.stop_reason": "completed"}
        [tracks] = points["museflow.enrichment.tracks"]
        assert isinstance(tracks, NumberDataPoint)
        assert tracks.value == 1
        assert tracks.attributes == {}

    @pytest.mark.wiremock("openrouter")
    async def test__fingerprints__only_those(
        self,
        async_session_db: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # Just discovered: no listener played it
        discovered_db = await TrackModelFactory.create_async(genres=[], moods=[])
        played_db = await UserTrackModelFactory.create_async(genres=[], moods=[], played_count=1)

        with caplog.at_level(logging.INFO):
            await track_enrich_work(fingerprints=[discovered_db.fingerprint])

        genres = dict((await async_session_db.execute(select(TrackModel.id, TrackModel.genres))).all())
        assert genres == {discovered_db.id: ["folk", "indie-folk"], played_db.track_id: []}
        assert "Enrichment of new tracks: 1 track(s) enriched, 0 batch(es) failed" in caplog.messages

    @pytest.mark.wiremock("openrouter")
    async def test__listener__most_played_up_to_the_cap(
        self,
        async_session_db: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        user: User,
    ) -> None:
        monkeypatch.setattr(enrich, "_LISTENER_MAX_TRACKS", 2)
        # The oldest: first of the ranking if it were not left to its own listener
        other_db = await UserTrackModelFactory.create_async(genres=[], moods=[], played_count=9)
        # Tagged, it counts in the cap: the same history imported again pays for no other track
        tagged_db, untagged_db, beyond_cap_db = [
            await UserTrackModelFactory.create_async(
                user_id=user.id, genres=genres, moods=["chill"], locales=[], played_count=played_count
            )
            for genres, played_count in ((["rock"], 3), ([], 2), ([], 1))
        ]

        await track_enrich_work(listener_id=user.id)

        stmt = select(TrackModel.id, TrackModel.genres, TrackModel.enrich_retry_at)
        tracks = {track_id: (genres, held) for track_id, genres, held in (await async_session_db.execute(stmt)).all()}
        # Nothing held: a track sent to the model without an answer would be
        assert tracks == {
            other_db.track_id: ([], None),
            tagged_db.track_id: (["rock"], None),
            untagged_db.track_id: (["folk", "indie-folk"], None),
            beyond_cap_db.track_id: ([], None),
        }

    async def test__service_budget__spent__stopped(
        self,
        async_session_db: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        collect_metrics: MetricsCollector,
    ) -> None:
        monkeypatch.setattr(app_settings, "LLM_SERVICE_BUDGETS", {LLMBudgetPeriod.WEEK: Decimal(2)})
        await LLMUsageModelFactory.create_async(user_id=None, cost=Decimal(2))
        user_track_db = await UserTrackModelFactory.create_async(genres=[], moods=[], played_count=1)

        with caplog.at_level(logging.INFO):
            await track_enrich_work()

        stmt = select(TrackModel.genres).where(TrackModel.id == user_track_db.track_id)
        assert (await async_session_db.execute(stmt)).scalar_one() == []
        assert (
            "Scheduled enrichment: 0 track(s) enriched, 0 batch(es) failed, stopped by its budget" in caplog.messages
        )

        points = collect_metrics()
        [run] = points["museflow.enrichment.runs"]
        assert isinstance(run, NumberDataPoint)
        assert run.value == 1
        assert run.attributes == {"museflow.enrichment.stop_reason": "budget"}
        [tracks] = points["museflow.enrichment.tracks"]
        assert isinstance(tracks, NumberDataPoint)
        assert tracks.value == 0
