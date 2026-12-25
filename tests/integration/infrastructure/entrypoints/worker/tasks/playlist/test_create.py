from collections.abc import Awaitable
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest
from kombu import Queue

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistJobInput
from museflow.application.inputs.explore import CreateExplorationPlaylistJobInput
from museflow.application.inputs.playlist import CreateHistoryPlaylistJobInput
from museflow.application.ports.cache import JobProgressCachePort
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import ProgressStep
from museflow.domain.enums import TrackSource
from museflow.domain.value_objects.job import JobProgress
from museflow.infrastructure.adapters.database.models import LLMUsageModel
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import UserTrackModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistTrackModel
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import PlaylistCreateJobResult
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_discovery_create_task
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_discovery_create_work
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_exploration_create_task
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_exploration_create_work
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_history_create_task
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_history_create_work
from museflow.infrastructure.settings.app import app_settings
from museflow.infrastructure.settings.openrouter import openrouter_settings

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker
from tests.integration.infrastructure.entrypoints.worker.conftest import EnrichmentWaiter
from tests.integration.infrastructure.entrypoints.worker.conftest import JobWaiter


@pytest.mark.wiremock("openrouter", "spotify")
class TestPlaylistCreateTasks:
    @pytest.fixture
    async def job(self, request: pytest.FixtureRequest, user: User) -> Job:
        """The job of `request.param`, its kind and its input, as the API records it."""
        kind, job_in = request.param
        job_db = await JobModelFactory.create_async(user_id=user.id, kind=kind, input=job_in.model_dump(mode="json"))
        return job_db.to_entity()

    @pytest.mark.parametrize(
        "job",
        [
            (
                JobKind.PLAYLIST_DISCOVERY_CREATE,
                CreateDiscoveryPlaylistJobInput(
                    prompt="lo-fi jazz and soul for focus", profile_name="winter", playlist_limit=2
                ),
            )
        ],
        indirect=True,
    )
    async def test__discovery__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        user: User,
        auth_token: OAuthProviderUserToken,
        job: Job,
        wait_for_job: JobWaiter,
        wait_for_enrichment: EnrichmentWaiter,
    ) -> None:
        profile_id = (await TasteProfileModelFactory.create_async(user_id=user.id, name="winter")).id

        playlist_discovery_create_task.apply_async(args=(str(job.id), str(user.id)), task_id=str(job.id))

        job_db = await wait_for_job(job.id, JobStatus.DONE)
        playlist_db = (await async_session_trans.execute(select(PlaylistModel))).scalar_one()
        assert job_db.result == {"playlist_id": str(playlist_db.id), "title": playlist_db.title, "tracks_count": 2}
        assert (playlist_db.type, playlist_db.profile_id, playlist_db.job_id) == (
            PlaylistType.DISCOVERY,
            profile_id,
            job_db.id,
        )
        # Its own calls: the user pays the enrichment that follows too
        usage_stmt = select(LLMUsageModel.step, LLMUsageModel.playlist_id).where(
            LLMUsageModel.operation == LLMOperation.DISCOVER
        )
        rows = (await async_session_trans.execute(usage_stmt)).all()
        assert sorted(rows) == [("advisor_artists", playlist_db.id), ("advisor_picks", playlist_db.id)]
        assert f"Job {job_db.id}: LLM cost $" in worker.logs

        # Its tracks enriched right after: the stub tags the first one
        await wait_for_enrichment()
        stmt = (
            select(TrackModel.genres)
            .join(UserTrackModel, UserTrackModel.track_id == TrackModel.id)
            .join(PlaylistTrackModel, PlaylistTrackModel.user_track_id == UserTrackModel.id)
            .where(PlaylistTrackModel.playlist_id == playlist_db.id, TrackModel.genres != [])
        )
        assert (await async_session_trans.execute(stmt)).scalar_one() == ["folk", "indie-folk"]

    @pytest.mark.parametrize(
        "job",
        [(JobKind.PLAYLIST_EXPLORATION_CREATE, CreateExplorationPlaylistJobInput(playlist_limit=2))],
        indirect=True,
    )
    async def test__exploration__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        user: User,
        auth_token: OAuthProviderUserToken,
        job: Job,
        wait_for_job: JobWaiter,
        wait_for_enrichment: EnrichmentWaiter,
    ) -> None:
        # The favourite artist, from the ratings: its catalogue is searched
        await UserTrackModelFactory.create_async(
            user_id=user.id, name="Cali Pachanguero", artists=["Grupo Niche"], score=9
        )

        playlist_exploration_create_task.apply_async(args=(str(job.id), str(user.id)), task_id=str(job.id))

        job_db = await wait_for_job(job.id, JobStatus.DONE)
        playlist_db = (await async_session_trans.execute(select(PlaylistModel))).scalar_one()
        assert job_db.result == {"playlist_id": str(playlist_db.id), "title": playlist_db.title, "tracks_count": 2}
        assert (playlist_db.type, playlist_db.job_id) == (PlaylistType.EXPLORE, job_db.id)

        # Its tracks enriched right after: the stub tags the first one
        await wait_for_enrichment()
        stmt = (
            select(TrackModel.genres)
            .join(UserTrackModel, UserTrackModel.track_id == TrackModel.id)
            .join(PlaylistTrackModel, PlaylistTrackModel.user_track_id == UserTrackModel.id)
            .where(PlaylistTrackModel.playlist_id == playlist_db.id, TrackModel.genres != [])
        )
        assert (await async_session_trans.execute(stmt)).scalar_one() == ["folk", "indie-folk"]

    @pytest.mark.parametrize(
        "job",
        [(JobKind.PLAYLIST_HISTORY_CREATE, CreateHistoryPlaylistJobInput(title="Winter"))],
        indirect=True,
    )
    async def test__history__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        user: User,
        auth_token: OAuthProviderUserToken,
        job: Job,
        wait_for_job: JobWaiter,
    ) -> None:
        await UserTrackModelFactory.create_batch_async(
            size=3, user_id=user.id, source=TrackSource.HISTORY, played_count=2
        )

        playlist_history_create_task.apply_async(args=(str(job.id), str(user.id)), task_id=str(job.id))

        job_db = await wait_for_job(job.id, JobStatus.DONE)
        playlist_db = (await async_session_trans.execute(select(PlaylistModel))).scalar_one()
        assert job_db.result == {
            "playlist_id": str(playlist_db.id),
            "title": "Winter",
            "tracks_count": 3,
        }
        assert (playlist_db.type, playlist_db.job_id) == (PlaylistType.HISTORY, job_db.id)


@pytest.mark.usefixtures("worker_wiring")
class TestPlaylistCreateWork:
    @pytest.fixture
    def advisor_settings_wiremock(self, openrouter_settings_wiremock: None, monkeypatch: pytest.MonkeyPatch) -> None:
        """A model WireMock lists, and the 2 pages per query its search stubs serve."""
        advisor = openrouter_settings.ADVISOR.with_model("google/gemini-3.5-flash")
        monkeypatch.setattr(openrouter_settings, "ADVISOR", advisor)
        monkeypatch.setattr(app_settings, "DISCOVERY_REQUESTED_ARTIST_TRACKS_PAGES", 2)

    @pytest.mark.wiremock("openrouter", "spotify")
    @pytest.mark.usefixtures("advisor_settings_wiremock", "spotify_settings_wiremock", "auth_token")
    @pytest.mark.parametrize(
        ("kind", "work"),
        [
            (JobKind.PLAYLIST_DISCOVERY_CREATE, playlist_discovery_create_work),
            (JobKind.PLAYLIST_EXPLORATION_CREATE, playlist_exploration_create_work),
        ],
        ids=["discovery", "exploration"],
    )
    async def test__progress(
        self,
        job_progress_cache: JobProgressCachePort,
        user: User,
        kind: JobKind,
        work: Callable[[Job], Awaitable[PlaylistCreateJobResult]],
    ) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, name="winter")
        await UserTrackModelFactory.create_async(
            user_id=user.id, name="Cali Pachanguero", artists=["Grupo Niche"], score=9
        )
        job_db = await JobModelFactory.create_async(
            user_id=user.id,
            kind=kind,
            status=JobStatus.RUNNING,
            input={"prompt": "lo-fi jazz and soul for focus", "profile_name": "winter", "playlist_limit": 2},
        )

        await work(job_db.to_entity())

        assert await job_progress_cache.get_many([job_db.id]) == {
            job_db.id: JobProgress(step=ProgressStep.PLAYLIST_CREATE)
        }

    @pytest.mark.parametrize(
        ("kind", "work"),
        [
            (JobKind.PLAYLIST_DISCOVERY_CREATE, playlist_discovery_create_work),
            (JobKind.PLAYLIST_EXPLORATION_CREATE, playlist_exploration_create_work),
        ],
        ids=["discovery", "exploration"],
    )
    async def test__redelivered__saved__returned_without_another(
        self,
        async_session_db: AsyncSession,
        batch_queue: Queue,
        user: User,
        kind: JobKind,
        work: Callable[[Job], Awaitable[PlaylistCreateJobResult]],
    ) -> None:
        # Its first try died once the playlist was saved, before the job was done: no token needed, nothing is called
        job_db = await JobModelFactory.create_async(user_id=user.id, kind=kind, status=JobStatus.RUNNING, input={})
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=user.id, job_id=job_db.id, user_track_ids=[user_track_db.id]
        )

        result = await work(job_db.to_entity())

        assert result == PlaylistCreateJobResult(playlist_id=playlist_db.id, title=playlist_db.title, tracks_count=1)
        assert len((await async_session_db.execute(select(PlaylistModel.id))).all()) == 1
        # The first try may have died before it queued the enrichment
        message = batch_queue.get(no_ack=True)
        assert message is not None
        assert message.headers["task"] == "track.enrich"
        args, kwargs, _ = message.decode()
        assert args == [str(user.id)]
        assert kwargs == {"playlist_id": str(playlist_db.id), "limit": None}

    async def test__history__redelivered__saved__returned_without_another(
        self,
        async_session_db: AsyncSession,
        batch_queue: Queue,
        user: User,
    ) -> None:
        job_db = await JobModelFactory.create_async(
            user_id=user.id, kind=JobKind.PLAYLIST_HISTORY_CREATE, status=JobStatus.RUNNING, input={}
        )
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=user.id, job_id=job_db.id, user_track_ids=[user_track_db.id]
        )

        result = await playlist_history_create_work(job_db.to_entity())

        assert result == PlaylistCreateJobResult(playlist_id=playlist_db.id, title=playlist_db.title, tracks_count=1)
        assert len((await async_session_db.execute(select(PlaylistModel.id))).all()) == 1
        # Its tracks come from the history, enriched at its import
        assert batch_queue.get(no_ack=True) is None
