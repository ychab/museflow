import logging
import uuid
from unittest import mock

import pytest

from museflow.application.outputs.progress import CandidatesFound
from museflow.application.outputs.progress import ProgressEvent
from museflow.application.outputs.progress import StepAdvanced
from museflow.application.outputs.progress import StepDone
from museflow.application.outputs.progress import StepResumed
from museflow.application.outputs.progress import StepStarted
from museflow.domain.enums import ProgressStep
from museflow.domain.exceptions import CacheUnavailableError
from museflow.domain.value_objects.job import JobProgress
from museflow.infrastructure.adapters.progress.job import JobProgressAdapter


class TestJobProgressAdapter:
    JOB_ID = uuid.uuid4()

    @pytest.fixture
    def adapter(self, mock_job_progress_cache: mock.AsyncMock) -> JobProgressAdapter:
        return JobProgressAdapter(mock_job_progress_cache, job_id=self.JOB_ID)

    @pytest.mark.parametrize(
        ("event", "progress"),
        [
            pytest.param(
                StepStarted(step=ProgressStep.DISCOVERY_ARTISTS, attempt=2, max_attempts=3),
                JobProgress(step=ProgressStep.DISCOVERY_ARTISTS, attempt=2),
                id="started",
            ),
            pytest.param(
                StepStarted(step=ProgressStep.HISTORY_SAVE, total=400),
                JobProgress(step=ProgressStep.HISTORY_SAVE, done=0, total=400),
                id="started_with_a_count",
            ),
            pytest.param(
                StepAdvanced(step=ProgressStep.HISTORY_SAVE, done=200, total=400),
                JobProgress(step=ProgressStep.HISTORY_SAVE, done=200, total=400),
                id="advanced",
            ),
            pytest.param(
                StepResumed(step=ProgressStep.TASTE_PERIODS, done=3, total=8),
                JobProgress(step=ProgressStep.TASTE_PERIODS, done=3, total=8),
                id="resumed",
            ),
        ],
    )
    async def test__publish__kept(
        self,
        adapter: JobProgressAdapter,
        mock_job_progress_cache: mock.AsyncMock,
        event: ProgressEvent,
        progress: JobProgress,
    ) -> None:
        await adapter.publish(event)

        mock_job_progress_cache.set.assert_awaited_once_with(self.JOB_ID, progress)

    @pytest.mark.parametrize(
        "event",
        [
            pytest.param(StepDone(step=ProgressStep.HISTORY_READ), id="step_done"),
            pytest.param(CandidatesFound(attempt=1, searches=[]), id="outcome"),
        ],
    )
    async def test__publish__last_step_left(
        self,
        adapter: JobProgressAdapter,
        mock_job_progress_cache: mock.AsyncMock,
        event: ProgressEvent,
    ) -> None:
        await adapter.publish(event)

        mock_job_progress_cache.set.assert_not_awaited()

    async def test__publish__cache_unavailable__goes_on(
        self,
        caplog: pytest.LogCaptureFixture,
        adapter: JobProgressAdapter,
        mock_job_progress_cache: mock.AsyncMock,
    ) -> None:
        mock_job_progress_cache.set.side_effect = CacheUnavailableError("The cache is down")

        with caplog.at_level(logging.WARNING):
            await adapter.publish(StepStarted(step=ProgressStep.PLAYLIST_CREATE))

        assert f"Job {self.JOB_ID}: step playlist_create not shown to its client: The cache is down" in caplog.text
