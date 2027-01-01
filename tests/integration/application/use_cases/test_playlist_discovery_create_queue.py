from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.playlist_discovery_create_queue import queue_playlist_discovery_create
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import TasteProfileStatusNotReadyError
from museflow.infrastructure.adapters.database.models import JobModel

from tests.integration.factories.models.taste import TasteProfileModelFactory


class TestQueuePlaylistDiscoveryCreate:
    async def test__nominal(self, user: User, auth_token: OAuthProviderUserToken, uow: UnitOfWorkPort) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, name="chosen", is_default=True)
        await TasteProfileModelFactory.create_async(user_id=user.id, name="latest")
        job_in = CreateDiscoveryPlaylistJobInput(prompt="lo-fi jazz for focus")

        job = await queue_playlist_discovery_create(user=user, job_in=job_in, default_budgets={}, uow=uow)

        assert (job.kind, job.status) == (JobKind.PLAYLIST_DISCOVERY_CREATE, JobStatus.PENDING)
        # The default profile, named: another one chosen before the job runs does not take its place
        assert job.input == {
            "provider": "spotify",
            "prompt": "lo-fi jazz for focus",
            "focus": None,
            "profile_name": "chosen",
            "title": None,
            "playlist_limit": 10,
        }
        async with uow:
            assert await uow.jobs.get(user.id, job.id) == job

    async def test__profile_name(self, user: User, auth_token: OAuthProviderUserToken, uow: UnitOfWorkPort) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, name="winter")
        await TasteProfileModelFactory.create_async(user_id=user.id, name="chosen", is_default=True)

        job = await queue_playlist_discovery_create(
            user=user, job_in=CreateDiscoveryPlaylistJobInput(profile_name="winter"), default_budgets={}, uow=uow
        )

        assert job.input["profile_name"] == "winter"

    async def test__provider_not_connected(
        self,
        user: User,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
    ) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, is_default=True)

        with pytest.raises(ProviderAuthTokenNotFoundError):
            await queue_playlist_discovery_create(
                user=user, job_in=CreateDiscoveryPlaylistJobInput(), default_budgets={}, uow=uow
            )

        assert (await async_session_db.execute(select(func.count()).select_from(JobModel))).scalar_one() == 0

    @pytest.mark.parametrize("profile_name", [None, "winter"], ids=["default", "named"])
    async def test__profile__not_found(
        self,
        user: User,
        auth_token: OAuthProviderUserToken,
        uow: UnitOfWorkPort,
        profile_name: str | None,
    ) -> None:
        await TasteProfileModelFactory.create_async(name="winter", is_default=True)  # Another user

        with pytest.raises(TasteProfileNotFoundError):
            await queue_playlist_discovery_create(
                user=user,
                job_in=CreateDiscoveryPlaylistJobInput(profile_name=profile_name),
                default_budgets={},
                uow=uow,
            )

    async def test__profile__building(
        self,
        user: User,
        auth_token: OAuthProviderUserToken,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
    ) -> None:
        await TasteProfileModelFactory.create_async(
            user_id=user.id, is_default=True, status=TasteProfileStatus.BUILDING
        )

        with pytest.raises(TasteProfileStatusNotReadyError):
            await queue_playlist_discovery_create(
                user=user, job_in=CreateDiscoveryPlaylistJobInput(), default_budgets={}, uow=uow
            )

        assert (await async_session_db.execute(select(func.count()).select_from(JobModel))).scalar_one() == 0
