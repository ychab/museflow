import asyncio
import logging
import uuid
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Final

from museflow.application.inputs.enrich import EnrichTracksConfigInput
from museflow.application.use_cases.track_enrich import EnrichTracksUseCase
from museflow.application.use_cases.user_to_enrich_list import get_user_ids_to_enrich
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
# What a user's run enriches at most: the sweep fills the gaps over the rounds, a part of their budget at a time
_RUN_MAX_TRACKS: Final[int] = 500


@celery_app.task(name="track.enrich_sweep")
def track_enrich_sweep_task() -> None:
    run_task(track_enrich_sweep_work())


@celery_app.task(name="track.enrich")
def track_enrich_task(user_id: str) -> None:
    run_task(track_enrich_work(uuid.UUID(user_id)))


async def track_enrich_sweep_work() -> None:
    """Queues a run for each user who has tracks without tags.

    Run by Celery beat, every `ENRICH_SCHEDULE_INTERVAL`: what a round or a run leaves (an outage, a spent budget, the
    tracks beyond its cap) is the next one's to do.
    """
    user_ids = await get_user_ids_to_enrich(uow=get_wiring().build_unit_of_work())

    # As the round itself: a run still waiting when the next round queues its own is dropped, or a late queue would
    # give a user several runs in a row
    interval = app_settings.ENRICH_SCHEDULE_INTERVAL
    expires = interval.total_seconds() if interval else None

    for user_id in user_ids:
        await asyncio.to_thread(
            track_enrich_task.apply_async,
            args=(str(user_id),),
            expires=expires,  # type: ignore[arg-type]  # the stub leaves out None, its default
        )

    logger.info(f"Enrichment queued for {len(user_ids)} user(s)", extra={"users_count": len(user_ids)})


async def track_enrich_work(user_id: uuid.UUID) -> None:
    """Enriches the most played of the user's tracks without tags, within their LLM budget."""
    wiring = get_wiring()

    config = EnrichTracksConfigInput(
        limit=_RUN_MAX_TRACKS,
        default_budgets=app_settings.LLM_BUDGETS,
        deadline=datetime.now(UTC) + _RUN_MAX_DURATION,
    )

    try:
        async with wiring.build_enricher() as enricher:
            use_case = EnrichTracksUseCase(
                uow=wiring.build_unit_of_work(),
                track_enricher=enricher,
                progress=LogProgressAdapter(),
            )
            report = await use_case.enrich(user_id, config)
    except TrackEnrichmentAbortedError as e:
        # Not worth a retry nor the dead-letter queue: the next round tries again
        logger.warning(f"Enrichment of user {user_id} aborted: {e}", extra={"user_id": str(user_id)})
        EnrichmentMetrics.record_aborted(e.enriched_count)
        return

    EnrichmentMetrics.record_ended(report.enriched_count, report.stop_reason)

    logger.info(
        f"Enrichment of user {user_id}: {report.enriched_count} track(s) enriched, "
        f"{report.error_count} batch(es) failed"
        + (f", stopped by its {report.stop_reason}" if report.stop_reason else ""),
        extra={
            "user_id": str(user_id),
            "enriched_count": report.enriched_count,
            "error_count": report.error_count,
            "stop_reason": report.stop_reason.value if report.stop_reason else None,
        },
    )
