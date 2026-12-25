import logging
from unittest import mock

import pytest

from museflow.application.services.job_notification import JobNotificationService
from museflow.domain.entities.user import UserPushSubscription
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus

from tests.unit.factories.entities.job import JobFactory
from tests.unit.factories.entities.user import UserPushSubscriptionFactory


class TestJobNotificationService:
    async def test__notify__not_configured(self, mock_uow: mock.AsyncMock) -> None:
        await JobNotificationService(mock_uow, push_sender=None).notify(JobFactory.build())

        mock_uow.__aenter__.assert_not_awaited()

    async def test__notify__outside_any_block(
        self,
        mock_uow: mock.AsyncMock,
        mock_user_push_subscription_repository: mock.AsyncMock,
        mock_push_sender: mock.AsyncMock,
    ) -> None:
        mock_user_push_subscription_repository.get_list.return_value = [UserPushSubscriptionFactory.build()]
        blocks_open: list[bool] = []

        async def send(subscription: UserPushSubscription, payload: dict[str, str]) -> None:
            blocks_open.append(mock_uow.block_open)

        mock_push_sender.send.side_effect = send

        await JobNotificationService(mock_uow, mock_push_sender).notify(JobFactory.build())

        assert blocks_open == [False]

    async def test__notify__payload(
        self,
        mock_uow: mock.AsyncMock,
        mock_user_push_subscription_repository: mock.AsyncMock,
        mock_push_sender: mock.AsyncMock,
    ) -> None:
        job = JobFactory.build(kind=JobKind.TASTE_BUILD, status=JobStatus.FAILED)
        subscription = UserPushSubscriptionFactory.build()
        mock_user_push_subscription_repository.get_list.return_value = [subscription]

        await JobNotificationService(mock_uow, mock_push_sender).notify(job)

        mock_push_sender.send.assert_awaited_once_with(
            subscription, {"kind": "taste_build", "job_id": str(job.id), "status": "failed"}
        )

    async def test__notify__unexpected_error__other_device_notified(
        self,
        caplog: pytest.LogCaptureFixture,
        mock_uow: mock.AsyncMock,
        mock_user_push_subscription_repository: mock.AsyncMock,
        mock_push_sender: mock.AsyncMock,
    ) -> None:
        job = JobFactory.build()
        mock_user_push_subscription_repository.get_list.return_value = UserPushSubscriptionFactory.batch(2)
        mock_push_sender.send.side_effect = [ValueError("Invalid EC key."), None]

        with caplog.at_level(logging.WARNING):
            await JobNotificationService(mock_uow, mock_push_sender).notify(job)

        assert mock_push_sender.send.await_count == 2
        [record] = caplog.records
        assert record.getMessage() == f"Job {job.id} not notified on a device: Invalid EC key."
        assert record.exc_info is not None

    async def test__notify__database_error(
        self,
        caplog: pytest.LogCaptureFixture,
        mock_uow: mock.AsyncMock,
        mock_user_push_subscription_repository: mock.AsyncMock,
        mock_push_sender: mock.AsyncMock,
    ) -> None:
        job = JobFactory.build()
        mock_user_push_subscription_repository.get_list.side_effect = ConnectionError("Database unreachable")

        with caplog.at_level(logging.ERROR):
            await JobNotificationService(mock_uow, mock_push_sender).notify(job)

        assert f"Job {job.id} not notified" in caplog.text
        assert "Database unreachable" in caplog.text
