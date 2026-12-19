import logging
from collections.abc import Iterator
from unittest import mock

import pytest

from museflow.application.inputs.history import ImportStreamingHistoryJobInput
from museflow.application.use_cases.track_history_import import ImportStreamingHistoryReport
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import FileStorageUnavailableError
from museflow.infrastructure.entrypoints.worker.tasks.track.history_import import track_history_import_work

from tests.unit.factories.entities.job import JobFactory

TARGET_PATH = "museflow.infrastructure.entrypoints.worker.tasks.track.history_import"


class TestTrackHistoryImportWork:
    @pytest.fixture
    def mock_get_wiring(self, mock_file_storage: mock.AsyncMock) -> Iterator[mock.Mock]:
        with mock.patch(f"{TARGET_PATH}.get_wiring") as patched:
            patched.return_value.build_file_storage.return_value = mock_file_storage
            yield patched

    @pytest.fixture
    def mock_get_user_by_id(self) -> Iterator[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.get_user_by_id", new_callable=mock.AsyncMock) as patched:
            yield patched

    @pytest.fixture
    def mock_extract_history_archive(self) -> Iterator[mock.AsyncMock]:
        with mock.patch(
            f"{TARGET_PATH}.extract_history_archive", new_callable=mock.AsyncMock, return_value=1
        ) as patched:
            yield patched

    @pytest.fixture
    def mock_import_history(self) -> Iterator[mock.AsyncMock]:
        with mock.patch(
            f"{TARGET_PATH}.ImportStreamingHistoryUseCase.import_history", new_callable=mock.AsyncMock
        ) as patched:
            yield patched

    @pytest.fixture
    def mock_queue_track_enrichment(self) -> Iterator[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.queue_track_enrichment", new_callable=mock.AsyncMock) as patched:
            yield patched

    @pytest.mark.usefixtures(
        "mock_get_wiring", "mock_get_user_by_id", "mock_extract_history_archive", "mock_queue_track_enrichment"
    )
    async def test__delete__storage_unavailable__imported(
        self,
        mock_import_history: mock.AsyncMock,
        mock_file_storage: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_import_history.return_value = ImportStreamingHistoryReport(items_read=6)
        mock_file_storage.delete.side_effect = FileStorageUnavailableError("The file storage is unavailable")
        job_in = ImportStreamingHistoryJobInput(prefix="history/1", provider=MusicProvider.SPOTIFY)
        job = JobFactory.build(input=job_in.model_dump(mode="json"))

        with caplog.at_level(logging.WARNING):
            report = await track_history_import_work(job)

        assert report.items_read == 6
        assert "upload left for the sweep" in caplog.text

    @pytest.mark.parametrize("error", [ConnectionError(), FileStorageUnavailableError()])
    async def test__transient_error__upload_kept(
        self,
        error: Exception,
        mock_get_wiring: mock.Mock,
        mock_get_user_by_id: mock.AsyncMock,
        mock_file_storage: mock.AsyncMock,
    ) -> None:
        mock_get_user_by_id.side_effect = error
        job_in = ImportStreamingHistoryJobInput(prefix="history/1", provider=MusicProvider.SPOTIFY)
        job = JobFactory.build(input=job_in.model_dump(mode="json"))

        with pytest.raises(type(error)):
            await track_history_import_work(job)

        # The next try extracts the archive again
        mock_file_storage.delete.assert_not_awaited()
