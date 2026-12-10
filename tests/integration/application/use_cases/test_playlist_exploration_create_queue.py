from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.explore import CreateExplorationPlaylistJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.playlist_exploration_create_queue import queue_playlist_exploration_create
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import TrackLibraryEmptyError
from museflow.infrastructure.adapters.database.models import JobModel

from tests.integration.factories.models.track import UserTrackModelFactory


class TestQueuePlaylistExplorationCreate:
    async def test__nominal(self, user: User, auth_token: OAuthProviderUserToken, uow: UnitOfWorkPort) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id)
        job_in = CreateExplorationPlaylistJobInput(title="Deep cuts", playlist_limit=5)

        job = await queue_playlist_exploration_create(user=user, job_in=job_in, default_budgets={}, uow=uow)

        assert (job.kind, job.status) == (JobKind.PLAYLIST_EXPLORATION_CREATE, JobStatus.PENDING)
        assert job.input == {"provider": "spotify", "prompt": None, "title": "Deep cuts", "playlist_limit": 5}

    async def test__provider_not_connected(
        self,
        user: User,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
    ) -> None:
        with pytest.raises(ProviderAuthTokenNotFoundError):
            await queue_playlist_exploration_create(
                user=user, job_in=CreateExplorationPlaylistJobInput(), default_budgets={}, uow=uow
            )

        assert (await async_session_db.execute(select(func.count()).select_from(JobModel))).scalar_one() == 0

    async def test__library_empty(
        self,
        user: User,
        auth_token: OAuthProviderUserToken,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
    ) -> None:
        with pytest.raises(TrackLibraryEmptyError):
            await queue_playlist_exploration_create(
                user=user, job_in=CreateExplorationPlaylistJobInput(), default_budgets={}, uow=uow
            )

        assert (await async_session_db.execute(select(func.count()).select_from(JobModel))).scalar_one() == 0
