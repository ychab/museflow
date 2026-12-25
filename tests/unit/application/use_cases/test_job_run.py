import logging
import uuid
from unittest import mock

import pytest

from museflow.application.use_cases.job_run import RunJobUseCase
from museflow.domain.enums import JobErrorCode
from museflow.domain.value_objects.job import JobError

from tests.unit.factories.entities.user import UserPushSubscriptionFactory


class TestRunJobUseCase:
    async def test__start__not_started(
        self,
        caplog: pytest.LogCaptureFixture,
        mock_uow: mock.AsyncMock,
        mock_job_repository: mock.AsyncMock,
        mock_push_sender: mock.AsyncMock,
        mock_job_progress_cache: mock.AsyncMock,
    ) -> None:
        job_id = uuid.uuid4()
        mock_job_repository.start.return_value = None
        use_case = RunJobUseCase(
            user_id=uuid.uuid4(),
            job_id=job_id,
            uow=mock_uow,
            push_sender=mock_push_sender,
            job_progress_cache=mock_job_progress_cache,
        )

        with caplog.at_level(logging.INFO):
            job = await use_case.start(resumed=False)

        assert job is None
        assert f"Job {job_id} not started" in caplog.text

    async def test__finish__not_running(
        self,
        caplog: pytest.LogCaptureFixture,
        mock_uow: mock.AsyncMock,
        mock_job_repository: mock.AsyncMock,
        mock_user_push_subscription_repository: mock.AsyncMock,
        mock_push_sender: mock.AsyncMock,
        mock_job_progress_cache: mock.AsyncMock,
    ) -> None:
        job_id = uuid.uuid4()
        mock_job_repository.finish.return_value = None
        mock_user_push_subscription_repository.get_list.return_value = [UserPushSubscriptionFactory.build()]
        use_case = RunJobUseCase(
            user_id=uuid.uuid4(),
            job_id=job_id,
            uow=mock_uow,
            push_sender=mock_push_sender,
            job_progress_cache=mock_job_progress_cache,
        )

        with caplog.at_level(logging.INFO):
            job = await use_case.finish(None)

        assert job is None
        assert f"Job {job_id} not finished: no longer running" in caplog.text
        assert f"Job {job_id} done" not in caplog.text
        # Ended elsewhere, announced there: its user is not told twice
        mock_push_sender.send.assert_not_awaited()

    async def test__fail__not_running(
        self,
        caplog: pytest.LogCaptureFixture,
        mock_uow: mock.AsyncMock,
        mock_job_repository: mock.AsyncMock,
        mock_user_push_subscription_repository: mock.AsyncMock,
        mock_push_sender: mock.AsyncMock,
        mock_job_progress_cache: mock.AsyncMock,
    ) -> None:
        job_id = uuid.uuid4()
        mock_job_repository.fail.return_value = None
        mock_user_push_subscription_repository.get_list.return_value = [UserPushSubscriptionFactory.build()]
        use_case = RunJobUseCase(
            user_id=uuid.uuid4(),
            job_id=job_id,
            uow=mock_uow,
            push_sender=mock_push_sender,
            job_progress_cache=mock_job_progress_cache,
        )

        with caplog.at_level(logging.WARNING):
            job = await use_case.fail(JobError(code=JobErrorCode.UNEXPECTED))

        assert job is None
        assert f"Job {job_id} not failed: no longer running" in caplog.text
        mock_push_sender.send.assert_not_awaited()
