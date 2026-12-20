import os
import signal
import subprocess
from pathlib import Path
from unittest import mock

import pytest
from tenacity import RetryError

from museflow.infrastructure.entrypoints.worker.main import celery_app

from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker


class TestCeleryWorker:
    @pytest.fixture
    def celery_worker(
        self, broker_url: str, database_uri: str, file_storage_dir: Path, tmp_path: Path
    ) -> CeleryWorker:
        """Not started: the test does it."""
        log_file = tmp_path / "worker.log"
        log_file.write_text("The logs of the worker")

        return CeleryWorker(
            broker_url=broker_url,
            database_uri=database_uri,
            file_storage_dir=file_storage_dir,
            log_file=log_file,
        )

    @pytest.fixture
    def mock_ping_unanswered(self, monkeypatch: pytest.MonkeyPatch) -> mock.Mock:
        mock_ping = mock.Mock(return_value=[])
        monkeypatch.setattr(celery_app.control, "ping", mock_ping)
        monkeypatch.setattr(CeleryWorker, "_READY_TIMEOUT_SECONDS", 0)
        return mock_ping

    @pytest.fixture
    def short_stop_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(CeleryWorker, "_STOP_TIMEOUT_SECONDS", 0.1)

    def test__start__never_ready__killed(
        self,
        celery_worker: CeleryWorker,
        mock_ping_unanswered: mock.Mock,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        with pytest.raises(RetryError):
            celery_worker.start()

        mock_ping_unanswered.assert_called_once()
        assert celery_worker._process.returncode == -signal.SIGKILL
        assert "The logs of the worker" in capsys.readouterr().out

    def test__stop__timeout__killed(
        self,
        celery_worker: CeleryWorker,
        short_stop_timeout: None,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        celery_worker.start()
        # Frozen, it never handles the signal that asks it to stop
        os.kill(celery_worker._process.pid, signal.SIGSTOP)

        with pytest.raises(subprocess.TimeoutExpired):
            celery_worker.stop()

        assert celery_worker._process.returncode == -signal.SIGKILL
        assert "The logs of the worker" in capsys.readouterr().out
