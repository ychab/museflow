import asyncio
import logging
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from unittest import mock

import pytest
from celery import Task

from museflow.domain.enums import JobErrorCode
from museflow.domain.value_objects.job import JobError
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.worker.jobs import run_job

from tests.unit.factories.entities.job import JobFactory

TARGET_PATH = "museflow.infrastructure.entrypoints.worker.jobs"


class TestRunJob:
    @pytest.fixture
    def mock_use_case(self) -> Iterator[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.RunJobUseCase") as patched:
            use_case = patched.return_value
            use_case.start = mock.AsyncMock(return_value=JobFactory.build())
            use_case.finish = mock.AsyncMock()
            use_case.fail = mock.AsyncMock()
            use_case.heartbeat = mock.AsyncMock(return_value=True)
            yield use_case

    @pytest.fixture
    def mock_get_wiring(self) -> Iterator[mock.Mock]:
        with mock.patch(f"{TARGET_PATH}.get_wiring") as patched:
            yield patched

    @pytest.fixture
    def mock_run_task(self) -> Iterator[mock.Mock]:
        with mock.patch(f"{TARGET_PATH}.run_task") as patched:
            yield patched

    @pytest.fixture
    def heartbeat_now(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A heartbeat at every turn of the event loop: the work below lasts a few of them
        monkeypatch.setattr(app_settings, "WORKER_JOB_HEARTBEAT_INTERVAL", timedelta(0))

    @pytest.fixture
    def task(self, request: pytest.FixtureRequest) -> mock.Mock:
        """A bound task on its try `request.param` (0: the first), out of 5."""
        task = mock.Mock(spec=Task)
        task.max_retries = 5
        task.request.retries = getattr(request, "param", 0)
        task.request.delivery_info = None
        return task

    @pytest.mark.parametrize("task", [1], indirect=True)
    async def test__retried__resumed(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
    ) -> None:
        run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), mock.AsyncMock(return_value=None))
        await mock_run_task.call_args.args[0]

        mock_use_case.start.assert_awaited_once_with(resumed=True)

    async def test__transient_error__retried(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
    ) -> None:
        with pytest.raises(ConnectionError):
            run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), mock.AsyncMock(side_effect=ConnectionError))
            await mock_run_task.call_args.args[0]

        # Celery retries it: the job stays running
        mock_use_case.fail.assert_not_awaited()

    @pytest.mark.parametrize("task", [5], indirect=True)
    async def test__transient_error__last_try__failed(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
    ) -> None:
        with pytest.raises(ConnectionError):
            run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), mock.AsyncMock(side_effect=ConnectionError))
            await mock_run_task.call_args.args[0]

        mock_use_case.fail.assert_awaited_once_with(JobError(code=JobErrorCode.UNAVAILABLE))

    async def test__heartbeat__job_lost__work_cancelled(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
        heartbeat_now: None,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_use_case.heartbeat.return_value = False
        work_cancelled = asyncio.Event()

        async def work(job: Any) -> None:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                work_cancelled.set()
                raise

        with caplog.at_level(logging.WARNING):
            run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), work)
            await mock_run_task.call_args.args[0]

        assert work_cancelled.is_set()
        mock_use_case.finish.assert_not_awaited()
        mock_use_case.fail.assert_not_awaited()
        assert "no longer running, failed by the sweeper" in caplog.text

    async def test__heartbeat__database_unreachable__sent_again(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
        heartbeat_now: None,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_use_case.heartbeat.side_effect = [ConnectionError("The database is unreachable"), True, True, True]

        async def work(job: Any) -> None:
            for _ in range(5):
                await asyncio.sleep(0)

        with caplog.at_level(logging.WARNING):
            run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), work)
            await mock_run_task.call_args.args[0]

        assert mock_use_case.heartbeat.await_count > 1
        mock_use_case.finish.assert_awaited_once_with(None)
        assert "Job heartbeat missed" in caplog.text

    async def test__heartbeat__error__job_failed(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
        heartbeat_now: None,
    ) -> None:
        mock_use_case.heartbeat.side_effect = ValueError("A bug in the heartbeat")

        async def work(job: Any) -> None:
            await asyncio.sleep(60)

        with pytest.raises(ValueError, match="A bug in the heartbeat"):
            run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), work)
            await mock_run_task.call_args.args[0]

        mock_use_case.fail.assert_awaited_once_with(JobError(code=JobErrorCode.UNEXPECTED))
