from typing import Final

from opentelemetry import metrics
from opentelemetry.metrics import Counter
from opentelemetry.metrics import Meter

from museflow.domain.enums import EnrichStopReason


class EnrichmentMetrics:
    _meter: Final[Meter] = metrics.get_meter("museflow")

    _STOP_REASON: Final[str] = "museflow.enrichment.stop_reason"

    _runs: Final[Counter] = _meter.create_counter(
        "museflow.enrichment.runs",
        unit="{run}",
        description="Scheduled enrichments ended, by what stopped them",
    )
    _tracks: Final[Counter] = _meter.create_counter(
        "museflow.enrichment.tracks",
        unit="{track}",
        description="Tracks enriched by the scheduled enrichment",
    )

    @classmethod
    def record_ended(cls, enriched_count: int, stop_reason: EnrichStopReason | None) -> None:
        """Records a run that gave its report; without a stop reason, it went through every batch."""
        cls._record_run(enriched_count, stop_reason or "completed")

    @classmethod
    def record_aborted(cls, enriched_count: int) -> None:
        """Records a run its enricher could not serve to the end; the tracks of its first batches are saved."""
        cls._record_run(enriched_count, "aborted")

    @classmethod
    def _record_run(cls, enriched_count: int, stop_reason: str) -> None:
        cls._runs.add(1, {cls._STOP_REASON: stop_reason})
        cls._tracks.add(enriched_count)
