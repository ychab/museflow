import logging
from collections.abc import Iterator
from unittest import mock

import pytest
from opentelemetry.sdk.metrics.export import NumberDataPoint

from museflow.domain.entities.user import User
from museflow.domain.exceptions import TrackEnrichmentAbortedError
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import track_enrich_work

from tests.conftest import MetricsCollector

TARGET_PATH = "museflow.infrastructure.entrypoints.worker.tasks.track.enrich"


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
        user: User,
    ) -> None:
        mock_use_case.enrich = mock.AsyncMock(
            side_effect=TrackEnrichmentAbortedError(2, 3, 5, reason="Insufficient credits")
        )

        with caplog.at_level(logging.WARNING):
            await track_enrich_work(user.id)

        assert (
            f"Enrichment of user {user.id} aborted: "
            "Enrichment stopped at batch 2/3 after 5 track(s): Insufficient credits" in caplog.messages
        )

        points = collect_metrics()
        [run] = points["museflow.enrichment.runs"]
        assert isinstance(run, NumberDataPoint)
        assert run.value == 1
        assert run.attributes == {"museflow.enrichment.stop_reason": "aborted"}
        [tracks] = points["museflow.enrichment.tracks"]
        assert isinstance(tracks, NumberDataPoint)
        assert tracks.value == 5
