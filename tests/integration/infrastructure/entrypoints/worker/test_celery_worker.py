import os
import signal
import subprocess
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

import pytest
from tenacity import RetryError
from tenacity import Retrying
from tenacity import retry_if_result
from tenacity import stop_after_delay
from tenacity import wait_fixed

from museflow.infrastructure.entrypoints.worker.main import celery_app

from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker


class TestCeleryWorker:
    @pytest.fixture
    def celery_worker(
        self,
        broker_url: str,
        database_uri: str,
        file_storage_dir: Path,
        tmp_path: Path,
    ) -> Iterator[CeleryWorker]:
        """Not started: the test does it. Killed at the end, should the test fail to."""
        log_file = tmp_path / "worker.log"
        log_file.write_text("The logs of the worker")

        worker = CeleryWorker(
            broker_url=broker_url,
            database_uri=database_uri,
            file_storage_dir=file_storage_dir,
            log_file=log_file,
        )
        yield worker

        with suppress(ProcessLookupError):
            worker.kill()

    @pytest.fixture
    def mock_ping_unanswered(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(celery_app.control, "ping", lambda **kwargs: [])
        monkeypatch.setattr(CeleryWorker, "_READY_TIMEOUT_SECONDS", 0)

    @pytest.fixture
    def short_stop_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(CeleryWorker, "_STOP_TIMEOUT_SECONDS", 0.1)

    @pytest.mark.usefixtures("mock_ping_unanswered")
    def test__start__never_ready__killed(
        self,
        celery_worker: CeleryWorker,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        with pytest.raises(RetryError):
            celery_worker.start()

        self._assert_no_process_left(celery_worker)
        assert "The logs of the worker" in capsys.readouterr().out

    @pytest.mark.usefixtures("short_stop_timeout")
    def test__stop__timeout__killed(
        self,
        celery_worker: CeleryWorker,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        celery_worker.start()
        # Frozen, it never handles the signal that asks it to stop
        os.kill(celery_worker._process.pid, signal.SIGSTOP)

        with pytest.raises(subprocess.TimeoutExpired):
            celery_worker.stop()

        self._assert_no_process_left(celery_worker)
        output = capsys.readouterr().out
        assert "The logs of the worker" in output
        # The stack of the child: the frozen main process writes none
        assert "(most recent call first)" in output

    @staticmethod
    def _assert_no_process_left(worker: CeleryWorker) -> None:
        # Its children too, the whole group: a killed one stays in it until the system reaps it
        until_gone = Retrying(stop=stop_after_delay(5), wait=wait_fixed(0.05), retry=retry_if_result(lambda _: True))

        with pytest.raises(ProcessLookupError):
            until_gone(os.killpg, worker._process.pid, 0)
