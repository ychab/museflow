import logging
import os
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.job_notification import JobNotificationService
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobStatus
from museflow.infrastructure.adapters.database.models import UserPushSubscriptionModel

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.user import UserPushSubscriptionModelFactory
from tests.integration.factories.models.user import UserSessionModelFactory
from tests.integration.utils.wiremock import WireMockContext


@pytest.mark.wiremock("spotify")
class TestJobNotificationService:
    @pytest.fixture
    async def job(self, user: User) -> Job:
        return (await JobModelFactory.create_async(user_id=user.id, status=JobStatus.DONE)).to_entity()

    @pytest.fixture
    async def phone_db(self, user: User) -> UserPushSubscriptionModel:
        user_session_db = await UserSessionModelFactory.create_async(user_id=user.id)
        return await UserPushSubscriptionModelFactory.create_async(
            session_id=user_session_db.id,
            endpoint=f"{os.environ['WIREMOCK_SPOTIFY_ADMIN_URL']}/push/{uuid.uuid4()}",
        )

    @pytest.fixture
    async def laptop_db(self, user: User) -> UserPushSubscriptionModel:
        user_session_db = await UserSessionModelFactory.create_async(user_id=user.id)
        return await UserPushSubscriptionModelFactory.create_async(
            session_id=user_session_db.id,
            endpoint=f"{os.environ['WIREMOCK_SPOTIFY_ADMIN_URL']}/push/{uuid.uuid4()}",
        )

    async def test__notify__nominal(
        self,
        uow: UnitOfWorkPort,
        push_sender: PushNotificationSenderPort,
        spotify_wiremock: WireMockContext,
        job: Job,
        phone_db: UserPushSubscriptionModel,
        laptop_db: UserPushSubscriptionModel,
    ) -> None:
        phone_path = f"/push/{phone_db.endpoint.rpartition('/')[2]}"
        laptop_path = f"/push/{laptop_db.endpoint.rpartition('/')[2]}"
        spotify_wiremock.create_mapping(method="POST", url_path=phone_path, status=201)
        spotify_wiremock.create_mapping(method="POST", url_path=laptop_path, status=201)

        await JobNotificationService(uow, push_sender).notify(job)

        assert len(spotify_wiremock.get_requests(phone_path)) == 1
        assert len(spotify_wiremock.get_requests(laptop_path)) == 1

    @pytest.mark.parametrize("status", [404, 410])
    async def test__notify__gone(
        self,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        push_sender: PushNotificationSenderPort,
        spotify_wiremock: WireMockContext,
        job: Job,
        phone_db: UserPushSubscriptionModel,
        laptop_db: UserPushSubscriptionModel,
        status: int,
    ) -> None:
        phone_path = f"/push/{phone_db.endpoint.rpartition('/')[2]}"
        laptop_path = f"/push/{laptop_db.endpoint.rpartition('/')[2]}"
        spotify_wiremock.create_mapping(method="POST", url_path=phone_path, status=status)
        spotify_wiremock.create_mapping(method="POST", url_path=laptop_path, status=201)

        await JobNotificationService(uow, push_sender).notify(job)

        subscription_ids = await async_session_db.scalars(select(UserPushSubscriptionModel.id))
        assert set(subscription_ids) == {laptop_db.id}

    async def test__notify__push_service_failing(
        self,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        push_sender: PushNotificationSenderPort,
        spotify_wiremock: WireMockContext,
        caplog: pytest.LogCaptureFixture,
        job: Job,
        phone_db: UserPushSubscriptionModel,
    ) -> None:
        phone_path = f"/push/{phone_db.endpoint.rpartition('/')[2]}"
        spotify_wiremock.create_mapping(method="POST", url_path=phone_path, status=500)

        with caplog.at_level(logging.WARNING):
            await JobNotificationService(uow, push_sender).notify(job)

        # One try, and the subscription kept for the next job
        assert len(spotify_wiremock.get_requests(phone_path)) == 1
        subscription_ids = await async_session_db.scalars(select(UserPushSubscriptionModel.id))
        assert set(subscription_ids) == {phone_db.id}
        assert f"Job {job.id} not notified on a device: 500" in caplog.text
        assert phone_db.endpoint not in caplog.text
