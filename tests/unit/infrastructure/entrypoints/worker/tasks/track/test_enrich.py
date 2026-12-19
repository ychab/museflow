import logging
import uuid
from collections.abc import Iterator
from unittest import mock

import pytest
from kombu.exceptions import OperationalError
from opentelemetry.sdk.metrics.export import NumberDataPoint

from museflow.domain.exceptions import TrackEnrichmentAbortedError
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import queue_track_enrichment
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import track_enrich_work

from tests.conftest import MetricsCollector

TARGET_PATH = "museflow.infrastructure.entrypoints.worker.tasks.track.enrich"


class TestQueueTrackEnrichment:
    @pytest.fixture
    def mock_apply_async(self) -> Iterator[mock.Mock]:
        with mock.patch(f"{TARGET_PATH}.track_enrich_task.apply_async") as patched:
            yield patched

    @pytest.mark.parametrize(
        ("fingerprints", "listener_id", "target"),
        [
            (["abc", "def"], None, "2 track(s)"),
            (None, uuid.UUID(int=1), "listener 00000000-0000-0000-0000-000000000001"),
        ],
        ids=["fingerprints", "listener"],
    )
    async def test__broker_unreachable__logged_not_raised(
        self,
        mock_apply_async: mock.Mock,
        fingerprints: list[str] | None,
        listener_id: uuid.UUID | None,
        target: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_apply_async.side_effect = OperationalError("Connection refused")

        with caplog.at_level(logging.WARNING):
            await queue_track_enrichment(fingerprints=fingerprints, listener_id=listener_id)

        assert caplog.messages == [f"Enrichment of new tracks not queued for {target}: Connection refused"]


class TestTrackEnrichWork:
    @pytest.fixture
    def mock_get_wiring(self) -> Iterator[mock.MagicMock]:
        with mock.patch(f"{TARGET_PATH}.get_wiring") as patched:
            yield patched

    @pytest.fixture
    def mock_use_case(self) -> Iterator[mock.MagicMock]:
        with mock.patch(f"{TARGET_PATH}.EnrichTracksUseCase") as patched:
            yield patched.return_value

    async def test__aborted__logged_not_raised(
        self,
        mock_get_wiring: mock.MagicMock,
        mock_use_case: mock.MagicMock,
        caplog: pytest.LogCaptureFixture,
        collect_metrics: MetricsCollector,
    ) -> None:
        mock_use_case.enrich = mock.AsyncMock(
            side_effect=TrackEnrichmentAbortedError(2, 3, 5, reason="Insufficient credits")
        )

        with caplog.at_level(logging.WARNING):
            await track_enrich_work()

        assert (
            "Scheduled enrichment aborted: Enrichment stopped at batch 2/3 after 5 track(s): Insufficient credits"
            in caplog.messages
        )

        points = collect_metrics()
        [run] = points["museflow.enrichment.runs"]
        assert isinstance(run, NumberDataPoint)
        assert run.value == 1
        assert run.attributes == {"museflow.enrichment.stop_reason": "aborted"}
        [tracks] = points["museflow.enrichment.tracks"]
        assert isinstance(tracks, NumberDataPoint)
        assert tracks.value == 5
