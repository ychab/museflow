import logging
from unittest import mock

import pytest

from museflow.application.services.job_progress import JobProgressService
from museflow.domain.enums import JobStatus
from museflow.domain.exceptions import CacheUnavailableError

from tests.unit.factories.entities.job import JobFactory


class TestJobProgressService:
    async def test__fill__cache_unavailable__left_out(
        self,
        caplog: pytest.LogCaptureFixture,
        mock_job_progress_cache: mock.AsyncMock,
    ) -> None:
        jobs = [JobFactory.build(status=JobStatus.RUNNING)]
        mock_job_progress_cache.get_many.side_effect = CacheUnavailableError("The cache is down")

        with caplog.at_level(logging.WARNING):
            jobs_filled = await JobProgressService(mock_job_progress_cache).fill(jobs)

        assert jobs_filled == jobs
        assert "Progress of 1 job(s) left out: The cache is down" in caplog.text

    async def test__clear__cache_unavailable__goes_on(
        self,
        caplog: pytest.LogCaptureFixture,
        mock_job_progress_cache: mock.AsyncMock,
    ) -> None:
        job = JobFactory.build()
        mock_job_progress_cache.delete.side_effect = CacheUnavailableError("The cache is down")

        with caplog.at_level(logging.WARNING):
            await JobProgressService(mock_job_progress_cache).clear(job.id)

        assert f"Job {job.id}: progress of its last attempt not cleared: The cache is down" in caplog.text
