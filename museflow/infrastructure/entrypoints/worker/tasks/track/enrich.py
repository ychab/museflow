import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Final

from museflow.application.inputs.enrich import EnrichTracksConfigInput
from museflow.application.use_cases.track_enrich import EnrichTracksUseCase
from museflow.domain.exceptions import TrackEnrichmentAbortedError
from museflow.infrastructure.adapters.progress.log import LogProgressAdapter
from museflow.infrastructure.entrypoints.worker.const import BATCH_CONSUMER_TIMEOUT
from museflow.infrastructure.entrypoints.worker.dependencies import get_wiring
from museflow.infrastructure.entrypoints.worker.dependencies import run_task
from museflow.infrastructure.entrypoints.worker.main import celery_app
from museflow.infrastructure.observability.telemetry.metrics.enrichment import EnrichmentMetrics
from museflow.infrastructure.settings.app import app_settings

logger = logging.getLogger(__name__)

# No batch starts past it: the half left of the consumer timeout covers the last batch and its LLM retries
_RUN_MAX_DURATION: Final[timedelta] = BATCH_CONSUMER_TIMEOUT / 2


@celery_app.task(name="track.enrich")
def track_enrich_task() -> None:
    run_task(track_enrich_work())


async def track_enrich_work() -> None:
    """Enriches the tracks most worth it, paid by the service within its budget.

    Run by Celery beat, every `ENRICH_SCHEDULE_INTERVAL`: what a run leaves (an outage, a spent budget, the end of its
    time) is the next one's to do.
    """
    wiring = get_wiring()

    config = EnrichTracksConfigInput(
        max_tracks_per_listener=app_settings.ENRICH_MAX_TRACKS_PER_LISTENER,
        budgets=app_settings.LLM_SERVICE_BUDGETS,
        deadline=datetime.now(UTC) + _RUN_MAX_DURATION,
    )

    try:
        async with wiring.build_enricher() as enricher:
            use_case = EnrichTracksUseCase(
                uow=wiring.build_unit_of_work(),
                track_enricher=enricher,
                progress=LogProgressAdapter(),
            )
            report = await use_case.enrich(config)
    except TrackEnrichmentAbortedError as e:
        # Not worth a retry nor the dead-letter queue: the next round tries again
        logger.warning(f"Scheduled enrichment aborted: {e}")
        EnrichmentMetrics.record_aborted(e.enriched_count)
        return

    EnrichmentMetrics.record_ended(report.enriched_count, report.stop_reason)

    logger.info(
        f"Scheduled enrichment: {report.enriched_count} track(s) enriched, {report.error_count} batch(es) failed"
        + (f", stopped by its {report.stop_reason}" if report.stop_reason else ""),
        extra={
            "enriched_count": report.enriched_count,
            "error_count": report.error_count,
            "stop_reason": report.stop_reason.value if report.stop_reason else None,
        },
    )
