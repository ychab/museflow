import contextvars
from collections.abc import Iterator
from typing import Final

import pytest

from museflow.infrastructure.entrypoints.worker.dependencies import WorkerProcess

# Set by the caller of a task, as Celery sets the span of the task
caller_value: Final[contextvars.ContextVar[str]] = contextvars.ContextVar("caller_value", default="none")


class TestWorkerProcess:
    @pytest.fixture
    def worker_process(self) -> Iterator[WorkerProcess]:
        worker_process = WorkerProcess()
        yield worker_process
        worker_process.close()

    @pytest.fixture
    def caller_context(self) -> Iterator[str]:
        token = caller_value.set("task span")
        yield "task span"
        caller_value.reset(token)

    def test__run__caller_context(self, worker_process: WorkerProcess, caller_context: str) -> None:
        async def read_caller_value() -> str:
            return caller_value.get()

        value = worker_process.run(read_caller_value())

        assert value == caller_context
