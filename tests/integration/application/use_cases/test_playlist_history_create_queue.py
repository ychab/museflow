from datetime import date

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.playlist import CreateHistoryPlaylistJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.playlist_history_create_queue import queue_playlist_history_create
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.user import User
from museflow.domain.enums import GenreTag
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import TrackLibraryEmptyError
from museflow.infrastructure.adapters.database.models import JobModel

from tests.integration.factories.models.track import UserTrackModelFactory


class TestQueuePlaylistHistoryCreate:
    async def test__nominal(self, user: User, auth_token: OAuthProviderUserToken, uow: UnitOfWorkPort) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY)
        job_in = CreateHistoryPlaylistJobInput(
            genres=[GenreTag.JAZZ], played_first_min=date(2020, 1, 1), locales=["fr"], limit=50
        )

        job = await queue_playlist_history_create(user=user, job_in=job_in, uow=uow)

        assert (job.kind, job.status) == (JobKind.PLAYLIST_HISTORY_CREATE, JobStatus.PENDING)
        assert CreateHistoryPlaylistJobInput.model_validate(job.input) == job_in

    async def test__provider_not_connected(
        self,
        user: User,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
    ) -> None:
        with pytest.raises(ProviderAuthTokenNotFoundError):
            await queue_playlist_history_create(user=user, job_in=CreateHistoryPlaylistJobInput(), uow=uow)

        assert (await async_session_db.execute(select(func.count()).select_from(JobModel))).scalar_one() == 0

    async def test__no_history_track(
        self,
        user: User,
        auth_token: OAuthProviderUserToken,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.DISCOVERY)

        with pytest.raises(TrackLibraryEmptyError):
            await queue_playlist_history_create(user=user, job_in=CreateHistoryPlaylistJobInput(), uow=uow)

        assert (await async_session_db.execute(select(func.count()).select_from(JobModel))).scalar_one() == 0
