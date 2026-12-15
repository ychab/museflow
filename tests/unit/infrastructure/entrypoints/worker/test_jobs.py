import asyncio
import logging
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any
from typing import Final
from unittest import mock

import pytest
from celery import Task
from opentelemetry.sdk.metrics.export import HistogramDataPoint
from opentelemetry.sdk.metrics.export import NumberDataPoint

from museflow.domain.entities.job import Job
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.exceptions import PlaylistNoTracksError
from museflow.domain.value_objects.job import JobError
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.worker.jobs import run_job

from tests.conftest import MetricsCollector
from tests.unit.factories.entities.job import JobFactory

TARGET_PATH = "museflow.infrastructure.entrypoints.worker.jobs"

STARTED_AT: Final[datetime] = datetime(2026, 1, 1, tzinfo=UTC)


class TestRunJob:
    @pytest.fixture
    def running_job(self) -> Job:
        """Waited 3 seconds, then started."""
        return JobFactory.build(
            kind=JobKind.TASTE_BUILD,
            status=JobStatus.RUNNING,
            created_at=STARTED_AT - timedelta(seconds=3),
            started_at=STARTED_AT,
        )

    @pytest.fixture
    def mock_use_case(self, running_job: Job) -> Iterator[mock.AsyncMock]:
        """Its job ends 90 seconds after its start."""
        finished_at = STARTED_AT + timedelta(seconds=90)

        with mock.patch(f"{TARGET_PATH}.RunJobUseCase") as patched:
            use_case = patched.return_value
            use_case.start = mock.AsyncMock(return_value=running_job)
            use_case.finish = mock.AsyncMock(
                return_value=replace(running_job, status=JobStatus.DONE, finished_at=finished_at)
            )
            use_case.fail = mock.AsyncMock(
                side_effect=lambda error: replace(
                    running_job, status=JobStatus.FAILED, finished_at=finished_at, error=error
                )
            )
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

    async def test__metrics__done(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
        collect_metrics: MetricsCollector,
    ) -> None:
        run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), mock.AsyncMock(return_value=None))
        await mock_run_task.call_args.args[0]

        points = collect_metrics()
        [wait] = points["museflow.job.wait"]
        assert isinstance(wait, HistogramDataPoint)
        assert (wait.count, wait.sum) == (1, 3)
        assert wait.attributes == {"museflow.job.kind": JobKind.TASTE_BUILD}
        assert wait.explicit_bounds == (0.1, 0.5, 1, 5, 15, 60, 300)
        [duration] = points["museflow.job.duration"]
        assert isinstance(duration, HistogramDataPoint)
        assert (duration.count, duration.sum) == (1, 90)
        assert duration.attributes == {
            "museflow.job.kind": JobKind.TASTE_BUILD,
            "museflow.job.status": JobStatus.DONE,
        }
        assert duration.explicit_bounds == (1, 5, 15, 30, 60, 120, 300, 600, 1200, 1800)
        [ended] = points["museflow.job.ended"]
        assert isinstance(ended, NumberDataPoint)
        assert ended.value == 1
        assert ended.attributes == {"museflow.job.kind": JobKind.TASTE_BUILD, "museflow.job.status": JobStatus.DONE}

    async def test__metrics__failed(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
        collect_metrics: MetricsCollector,
    ) -> None:
        run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), mock.AsyncMock(side_effect=PlaylistNoTracksError))
        await mock_run_task.call_args.args[0]

        points = collect_metrics()
        [ended] = points["museflow.job.ended"]
        assert ended.attributes == {
            "museflow.job.kind": JobKind.TASTE_BUILD,
            "museflow.job.status": JobStatus.FAILED,
            "error.type": JobErrorCode.PLAYLIST_NO_TRACKS,
        }
        # The reason stays out of the histogram: each would multiply its buckets
        [duration] = points["museflow.job.duration"]
        assert duration.attributes == {
            "museflow.job.kind": JobKind.TASTE_BUILD,
            "museflow.job.status": JobStatus.FAILED,
        }

    @pytest.mark.parametrize(
        "error",
        [
            pytest.param(None, id="finish"),
            pytest.param(PlaylistNoTracksError(), id="expected_error"),
        ],
    )
    async def test__metrics__ended_elsewhere__not_counted(
        self,
        error: Exception | None,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
        collect_metrics: MetricsCollector,
    ) -> None:
        mock_use_case.finish.return_value = None
        mock_use_case.fail.side_effect = None
        mock_use_case.fail.return_value = None

        run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), mock.AsyncMock(return_value=None, side_effect=error))
        await mock_run_task.call_args.args[0]

        assert collect_metrics().keys() == {"museflow.job.wait"}

    async def test__metrics__unexpected_error__ended_elsewhere__not_counted(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
        collect_metrics: MetricsCollector,
    ) -> None:
        mock_use_case.fail.side_effect = None
        mock_use_case.fail.return_value = None

        with pytest.raises(ValueError, match="A bug"):
            run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), mock.AsyncMock(side_effect=ValueError("A bug")))
            await mock_run_task.call_args.args[0]

        assert collect_metrics().keys() == {"museflow.job.wait"}

    @pytest.mark.parametrize("task", [1], indirect=True)
    async def test__retried__resumed(
        self,
        task: mock.Mock,
        mock_use_case: mock.AsyncMock,
        mock_get_wiring: mock.Mock,
        mock_run_task: mock.Mock,
        collect_metrics: MetricsCollector,
    ) -> None:
        run_job(task, str(uuid.uuid4()), str(uuid.uuid4()), mock.AsyncMock(return_value=None))
        await mock_run_task.call_args.args[0]

        mock_use_case.start.assert_awaited_once_with(resumed=True)
        # The wait was counted on its first start
        assert collect_metrics().keys() == {"museflow.job.ended", "museflow.job.duration"}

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
