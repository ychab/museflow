import uuid
from collections.abc import Awaitable
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistJobInput
from museflow.application.inputs.explore import CreateExplorationPlaylistJobInput
from museflow.application.inputs.playlist import CreateHistoryPlaylistJobInput
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import TrackSource
from museflow.infrastructure.adapters.database.models import JobModel
from museflow.infrastructure.adapters.database.models import LLMUsageModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import PlaylistCreateJobResult
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_discovery_create_task
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_discovery_create_work
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_exploration_create_task
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_exploration_create_work
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_history_create_task
from museflow.infrastructure.entrypoints.worker.tasks.playlist.create import playlist_history_create_work

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker
from tests.integration.infrastructure.entrypoints.worker.conftest import JobWaiter


@pytest.mark.wiremock("openrouter", "spotify")
class TestPlaylistCreateTasks:
    async def test__discovery__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        user: User,
        auth_token: OAuthProviderUserToken,
        wait_for_job: JobWaiter,
    ) -> None:
        profile_id = (await TasteProfileModelFactory.create_async(user_id=user.id, name="winter")).id
        job_db = await self._create_job(
            async_session_trans,
            user.id,
            JobKind.PLAYLIST_DISCOVERY_CREATE,
            CreateDiscoveryPlaylistJobInput(
                prompt="lo-fi jazz and soul for focus", profile_name="winter", playlist_limit=2
            ),
        )

        playlist_discovery_create_task.apply_async(args=(str(job_db.id), str(user.id)), task_id=str(job_db.id))

        job_db = await wait_for_job(job_db.id, JobStatus.DONE)
        playlist_db = await self._get_playlist(async_session_trans, user.id)
        assert job_db.result == {"playlist_id": str(playlist_db.id), "name": playlist_db.name, "tracks_count": 2}
        assert (playlist_db.type, playlist_db.profile_id, playlist_db.job_id) == (
            PlaylistType.DISCOVERY,
            profile_id,
            job_db.id,
        )
        rows = (await async_session_trans.execute(select(LLMUsageModel.step, LLMUsageModel.playlist_id))).all()
        assert sorted(rows) == [("advisor_artists", playlist_db.id), ("advisor_picks", playlist_db.id)]
        assert f"Job {job_db.id}: LLM cost $" in worker.logs

    async def test__exploration__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        user: User,
        auth_token: OAuthProviderUserToken,
        wait_for_job: JobWaiter,
    ) -> None:
        # The favourite artist, from the ratings: its catalogue is searched
        await TrackModelFactory.create_async(
            user_id=user.id, name="Cali Pachanguero", artists=["Grupo Niche"], score=9
        )
        job_db = await self._create_job(
            async_session_trans,
            user.id,
            JobKind.PLAYLIST_EXPLORATION_CREATE,
            CreateExplorationPlaylistJobInput(playlist_limit=2),
        )

        playlist_exploration_create_task.apply_async(args=(str(job_db.id), str(user.id)), task_id=str(job_db.id))

        job_db = await wait_for_job(job_db.id, JobStatus.DONE)
        playlist_db = await self._get_playlist(async_session_trans, user.id)
        assert job_db.result == {"playlist_id": str(playlist_db.id), "name": playlist_db.name, "tracks_count": 2}
        assert (playlist_db.type, playlist_db.job_id) == (PlaylistType.EXPLORE, job_db.id)

    async def test__history__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        user: User,
        auth_token: OAuthProviderUserToken,
        wait_for_job: JobWaiter,
    ) -> None:
        await TrackModelFactory.create_batch_async(size=3, user_id=user.id, source=TrackSource.HISTORY, played_count=2)
        job_db = await self._create_job(
            async_session_trans,
            user.id,
            JobKind.PLAYLIST_HISTORY_CREATE,
            CreateHistoryPlaylistJobInput(name_suffix="Winter"),
        )

        playlist_history_create_task.apply_async(args=(str(job_db.id), str(user.id)), task_id=str(job_db.id))

        job_db = await wait_for_job(job_db.id, JobStatus.DONE)
        playlist_db = await self._get_playlist(async_session_trans, user.id)
        assert job_db.result == {
            "playlist_id": str(playlist_db.id),
            "name": "[MF] - History - Winter",
            "tracks_count": 3,
        }
        assert (playlist_db.type, playlist_db.job_id) == (PlaylistType.HISTORY, job_db.id)

    @staticmethod
    async def _create_job(
        session: AsyncSession,
        user_id: uuid.UUID,
        kind: JobKind,
        job_in: CreateDiscoveryPlaylistJobInput | CreateExplorationPlaylistJobInput | CreateHistoryPlaylistJobInput,
    ) -> JobModel:
        """Records the job, as the API does; the test sends the task, as the relay does."""
        job_db = await JobModelFactory.create_async(user_id=user_id, kind=kind, input=job_in.model_dump(mode="json"))
        await session.commit()
        return job_db

    @staticmethod
    async def _get_playlist(session: AsyncSession, user_id: uuid.UUID) -> PlaylistModel:
        # The worker wrote the row: read it again, not from the identity map
        statement = (
            select(PlaylistModel).where(PlaylistModel.user_id == user_id).execution_options(populate_existing=True)
        )
        return (await session.execute(statement)).scalar_one()


@pytest.mark.usefixtures("worker_wiring")
class TestPlaylistCreateWork:
    @pytest.mark.parametrize(
        ("kind", "work"),
        [
            (JobKind.PLAYLIST_DISCOVERY_CREATE, playlist_discovery_create_work),
            (JobKind.PLAYLIST_EXPLORATION_CREATE, playlist_exploration_create_work),
            (JobKind.PLAYLIST_HISTORY_CREATE, playlist_history_create_work),
        ],
        ids=["discovery", "exploration", "history"],
    )
    async def test__redelivered__saved__returned_without_another(
        self,
        async_session_db: AsyncSession,
        user: User,
        kind: JobKind,
        work: Callable[[Job], Awaitable[PlaylistCreateJobResult]],
    ) -> None:
        # Its first try died once the playlist was saved, before the job was done: no token needed, nothing is called
        job_db = await JobModelFactory.create_async(user_id=user.id, kind=kind, status=JobStatus.RUNNING, input={})
        track_db = await TrackModelFactory.create_async(user_id=user.id)
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=user.id, job_id=job_db.id, track_ids=[track_db.id]
        )

        result = await work(job_db.to_entity())

        assert result == PlaylistCreateJobResult(playlist_id=playlist_db.id, name=playlist_db.name, tracks_count=1)
        assert len((await async_session_db.execute(select(PlaylistModel.id))).all()) == 1
