import asyncio
import logging
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest
from kombu import Queue
from opentelemetry.sdk.metrics.export import NumberDataPoint

from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import track_enrich_sweep_task
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import track_enrich_sweep_work
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import track_enrich_work
from museflow.infrastructure.settings.app import app_settings

from tests.conftest import MetricsCollector
from tests.integration.factories.models.llm import LLMUsageModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker


@pytest.mark.wiremock("openrouter")
class TestTrackEnrichTask:
    async def test__nominal(self, worker: CeleryWorker, async_session_trans: AsyncSession) -> None:
        user_track_db = await UserTrackModelFactory.create_async(genres=[], moods=[], played_count=1)

        # As Celery beat does: the sweep queues the run of the user
        track_enrich_sweep_task.delay()

        assert await self._wait_for_genres(async_session_trans, user_track_db.track_id) == ["folk", "indie-folk"]

    async def _wait_for_genres(self, session: AsyncSession, track_id: uuid.UUID) -> list[str]:
        """Polls the track the worker enriches until it has genres."""
        stmt = select(TrackModel.genres).where(TrackModel.id == track_id).execution_options(populate_existing=True)

        async with asyncio.timeout(30):
            while not (genres := (await session.execute(stmt)).scalar_one()):
                await session.commit()  # a new snapshot for the next read
                await asyncio.sleep(0.2)

        return genres


@pytest.mark.usefixtures("worker_wiring")
class TestTrackEnrichSweepWork:
    async def test__run_queued_up_to_the_cap(self, batch_queue: Queue) -> None:
        user_track_db = await UserTrackModelFactory.create_async(genres=[])

        await track_enrich_sweep_work()

        message = batch_queue.get(no_ack=True)
        assert message is not None
        assert message.headers["task"] == "track.enrich"
        args, kwargs, _ = message.decode()
        assert args == [str(user_track_db.user_id)]
        assert kwargs == {"limit": 500}
        assert batch_queue.get(no_ack=True) is None


@pytest.mark.wiremock("openrouter")
@pytest.mark.usefixtures("worker_wiring", "openrouter_settings_wiremock")
class TestTrackEnrichWork:
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        caplog: pytest.LogCaptureFixture,
        collect_metrics: MetricsCollector,
        user: User,
    ) -> None:
        favourite_db, other_db = [
            await UserTrackModelFactory.create_async(user_id=user.id, genres=[], played_count=played_count)
            for played_count in (2, 1)
        ]

        with caplog.at_level(logging.INFO):
            await track_enrich_work(user.id, limit=1)

        genres = dict((await async_session_db.execute(select(TrackModel.id, TrackModel.genres))).all())
        assert genres == {favourite_db.track_id: ["folk", "indie-folk"], other_db.track_id: []}
        assert f"Enrichment of user {user.id}: 1 track(s) enriched, 0 batch(es) failed" in caplog.messages

        points = collect_metrics()
        [run] = points["museflow.enrichment.runs"]
        assert isinstance(run, NumberDataPoint)
        assert run.value == 1
        assert run.attributes == {"museflow.enrichment.stop_reason": "completed"}
        [tracks] = points["museflow.enrichment.tracks"]
        assert isinstance(tracks, NumberDataPoint)
        assert tracks.value == 1
        assert tracks.attributes == {}

    async def test__fingerprints__only_those(self, async_session_db: AsyncSession, user: User) -> None:
        # Just discovered: never played, it would come last
        played_db, discovered_db = [
            await UserTrackModelFactory.create_async(user_id=user.id, genres=[], played_count=played_count)
            for played_count in (1, 0)
        ]
        stmt = select(TrackModel.fingerprint).where(TrackModel.id == discovered_db.track_id)
        fingerprint = (await async_session_db.execute(stmt)).scalar_one()

        await track_enrich_work(user.id, fingerprints=[fingerprint])

        genres = dict((await async_session_db.execute(select(TrackModel.id, TrackModel.genres))).all())
        assert genres == {played_db.track_id: [], discovered_db.track_id: ["folk", "indie-folk"]}

    async def test__budget__spent__stops_that_user_only(
        self,
        async_session_db: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        collect_metrics: MetricsCollector,
        user: User,
    ) -> None:
        monkeypatch.setattr(app_settings, "LLM_BUDGETS", {LLMBudgetPeriod.WEEK: Decimal(2)})
        await LLMUsageModelFactory.create_async(user_id=user.id, cost=Decimal(2))
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id, genres=[])
        other_user_track_db = await UserTrackModelFactory.create_async(genres=[])

        with caplog.at_level(logging.INFO):
            await track_enrich_work(user.id)
            await track_enrich_work(other_user_track_db.user_id)

        genres = dict((await async_session_db.execute(select(TrackModel.id, TrackModel.genres))).all())
        assert genres == {user_track_db.track_id: [], other_user_track_db.track_id: ["folk", "indie-folk"]}
        assert (
            f"Enrichment of user {user.id}: 0 track(s) enriched, 0 batch(es) failed, stopped by its budget"
            in caplog.messages
        )

        points = collect_metrics()
        stopped, completed = points["museflow.enrichment.runs"]
        assert stopped.attributes == {"museflow.enrichment.stop_reason": "budget"}
        assert completed.attributes == {"museflow.enrichment.stop_reason": "completed"}
        [tracks] = points["museflow.enrichment.tracks"]
        assert isinstance(tracks, NumberDataPoint)
        assert tracks.value == 1
