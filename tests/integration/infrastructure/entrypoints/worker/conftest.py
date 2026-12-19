import re
import uuid
from collections.abc import Awaitable
from collections.abc import Callable
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import anyio
import pytest
from kombu import Queue

from museflow.domain.enums import JobStatus
from museflow.infrastructure.adapters.database.models import JobModel
from museflow.infrastructure.entrypoints.wiring import Wiring
from museflow.infrastructure.entrypoints.worker import dependencies

from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker

WAIT_TIMEOUT_SECONDS: Final[float] = 30.0

# Waits until a job reaches a status, then returns it
type JobWaiter = Callable[[uuid.UUID, JobStatus], Awaitable[JobModel]]
# Waits until the enrichment a job queued ended
type EnrichmentWaiter = Callable[[], Awaitable[None]]


@pytest.fixture
def worker(
    broker_url: str,
    batch_queue: Queue,
    database_uri: str,
    file_storage_dir: Path,
    tmp_path: Path,
    async_session_trans: AsyncSession,
) -> Iterator[CeleryWorker]:
    """A worker on the test database: its tasks commit, so the test reads with `async_session_trans`.

    It starts on an empty batch queue: a job run by another test leaves there the enrichment it queued. Its logs print
    at the end, which pytest shows for a failed test only.
    """
    with CeleryWorker(
        broker_url=broker_url,
        database_uri=database_uri,
        file_storage_dir=file_storage_dir,
        log_file=tmp_path / "worker.log",
    ) as worker:
        yield worker

    print(worker.logs)


@pytest.fixture
def worker_wiring(wiring: Wiring, broker_url: str, monkeypatch: pytest.MonkeyPatch) -> Wiring:
    """The wiring `get_wiring()` hands to a task's work called in the test, with no worker: on the test database, each
    unit of work block in a savepoint of the test transaction. A task it queues lands on the test virtual host.
    """
    monkeypatch.setattr(dependencies, "process", SimpleNamespace(wiring=wiring))
    return wiring


@pytest.fixture
def wait_for_job(async_session_trans: AsyncSession) -> JobWaiter:
    """Polls the job a worker runs, as a client would, until it reaches the status."""

    async def wait(job_id: uuid.UUID, status: JobStatus) -> JobModel:
        with anyio.fail_after(WAIT_TIMEOUT_SECONDS):
            while True:
                async_session_trans.expire_all()
                statement = select(JobModel).where(JobModel.id == job_id)
                job_db = (await async_session_trans.execute(statement)).scalar_one()
                if job_db.status == status:
                    return job_db
                await anyio.sleep(0.2)

    return wait


@pytest.fixture
def wait_for_enrichment(worker: CeleryWorker) -> EnrichmentWaiter:
    """Polls the logs of the worker until the enrichment its job queued ended.

    A worker stopped in the middle of a task loses the coverage of its process, the job's included.
    """

    async def wait() -> None:
        with anyio.fail_after(WAIT_TIMEOUT_SECONDS):
            while not re.search(r"Task track\.enrich\[.+\] succeeded", worker.logs):
                await anyio.sleep(0.2)

    return wait
