import asyncio
import logging
import uuid
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Final

from kombu.exceptions import KombuError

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
# The most played tracks of a listener their run looks at, tagged ones included, so that importing the same history
# again pays for nothing new: a few batches, enough to give genres to the playlists made right after an import
_LISTENER_MAX_TRACKS: Final[int] = 500


@celery_app.task(name="track.enrich")
def track_enrich_task(fingerprints: list[str] | None = None, listener_id: str | None = None) -> None:
    run_task(track_enrich_work(fingerprints, uuid.UUID(listener_id) if listener_id else None))


async def queue_track_enrichment(
    fingerprints: list[str] | None = None,
    listener_id: uuid.UUID | None = None,
) -> None:
    """Queues the enrichment of the tracks a user just brought in: those given, or their most played.

    Two runs queued for the same tracks never pay them twice: the second finds them held or enriched.
    Accepted risk: with the broker down, the enrichment is lost, as the job that brought the tracks must not fail on
    it.
    """
    try:
        await asyncio.to_thread(
            track_enrich_task.apply_async,
            kwargs={"fingerprints": fingerprints, "listener_id": str(listener_id) if listener_id else None},
        )
    except (KombuError, OSError) as e:
        target = f"listener {listener_id}" if listener_id else f"{len(fingerprints or [])} track(s)"
        logger.warning(f"Enrichment of new tracks not queued for {target}: {e}")


async def track_enrich_work(fingerprints: list[str] | None = None, listener_id: uuid.UUID | None = None) -> None:
    """Enriches the tracks given, or a listener's most played, paid by the service within its budget.

    Without arguments, it is the scheduled run of Celery beat, on the tracks most worth it: what it leaves (an outage,
    a spent budget, the end of its time) is the next one's to do. Accepted risk: what a run for given tracks or a
    listener leaves is not queued again.
    """
    wiring = get_wiring()
    scheduled = fingerprints is None and listener_id is None
    label = "Scheduled enrichment" if scheduled else "Enrichment of new tracks"

    max_tracks_per_listener = _LISTENER_MAX_TRACKS if listener_id else None
    if scheduled:
        max_tracks_per_listener = app_settings.ENRICH_MAX_TRACKS_PER_LISTENER

    config = EnrichTracksConfigInput(
        fingerprints=fingerprints,
        listener_id=listener_id,
        max_tracks_per_listener=max_tracks_per_listener,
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
        # Not worth a retry nor the dead-letter queue: an outage or a lack of credits outlasts them
        logger.warning(f"{label} aborted: {e}")
        EnrichmentMetrics.record_aborted(e.enriched_count)
        return

    EnrichmentMetrics.record_ended(report.enriched_count, report.stop_reason)

    logger.info(
        f"{label}: {report.enriched_count} track(s) enriched, {report.error_count} batch(es) failed"
        + (f", stopped by its {report.stop_reason}" if report.stop_reason else ""),
        extra={
            "enriched_count": report.enriched_count,
            "error_count": report.error_count,
            "stop_reason": report.stop_reason.value if report.stop_reason else None,
        },
    )
