import dataclasses
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC
from datetime import datetime

from museflow.application.inputs.enrich import EnrichTracksConfigInput
from museflow.application.outputs.progress import StepAdvanced
from museflow.application.outputs.progress import StepDone
from museflow.application.outputs.progress import StepStarted
from museflow.application.ports.enrichers.track import TrackEnricherPort
from museflow.application.ports.progress import ProgressPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.llm_budget import LLMBudgetService
from museflow.application.services.llm_usage import LLMUsageService
from museflow.domain.entities.track import Track
from museflow.domain.enums import EnrichField
from museflow.domain.enums import EnrichStopReason
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import ProgressStep
from museflow.domain.exceptions import EnricherRateLimitExceededError
from museflow.domain.exceptions import EnricherUnavailableError
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.domain.exceptions import TrackEnrichmentAbortedError
from museflow.domain.exceptions import TrackEnrichmentError
from museflow.domain.value_objects.track import TrackEnrichment

logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class EnrichTracksReport:
    enriched_count: int
    error_count: int
    not_found_count: int = 0  # fingerprints asked for that match no track of the user
    stop_reason: EnrichStopReason | None = None  # None: the run went through every batch


class EnrichTracksUseCase:
    def __init__(
        self,
        uow: UnitOfWorkPort,
        track_enricher: TrackEnricherPort,
        progress: ProgressPort,
    ) -> None:
        self._uow = uow
        self._track_enricher = track_enricher
        self._progress = progress
        self._llm_usage = LLMUsageService(uow=uow)
        self._llm_budget = LLMBudgetService(uow=uow)

    async def enrich(self, user_id: uuid.UUID, config: EnrichTracksConfigInput) -> EnrichTracksReport:
        """Enriches the user's tracks batch by batch; each batch is saved at once with its cost, so a stop keeps both.

        The user pays, and the tags go to the catalog: another listener of the track never pays for it again. A run
        holds each batch's tracks before paying for them, so that two runs at once never pay the same track.

        Raises:
            TrackEnrichmentAbortedError: If the enricher cannot serve any batch (auth, credits, outage, rate
                limit), or after `max_consecutive_failures` failed batches in a row, since a failed batch may still be
                billed.
        """
        run_id = uuid.uuid4()

        # What the enricher spent since its last batch is saved whatever the outcome: an aborted run was billed too.
        try:
            report = await self._enrich(user_id, config, run_id)
        finally:
            if usages := self._track_enricher.pop_usages():
                await self._llm_usage.save(
                    user_id=user_id,
                    run_id=run_id,
                    operation=LLMOperation.ENRICH,
                    usages=usages,
                )
        return report

    async def _enrich(
        self,
        user_id: uuid.UUID,
        config: EnrichTracksConfigInput,
        run_id: uuid.UUID,
    ) -> EnrichTracksReport:
        missing_fields = None if config.force else config.fields
        not_found_count = 0

        async with self._uow as uow:
            track_ids = await uow.tracks.rank_for_enrichment(
                user_id,
                missing_fields=missing_fields,
                fingerprints=config.fingerprints,
                limit=config.limit,
            )
            if config.fingerprints is not None:
                known = await uow.tracks.get_known_identifiers(user_id, config.fingerprints)
                not_found_count = len(set(config.fingerprints)) - len(known.fingerprints)

        if not track_ids:
            return EnrichTracksReport(enriched_count=0, error_count=0, not_found_count=not_found_count)

        chunks = [track_ids[i : i + config.batch_size] for i in range(0, len(track_ids), config.batch_size)]
        total_batches = len(chunks)
        enriched_count = error_count = consecutive_failures = tracks_done = 0
        last_failure = ""
        stop_reason = None

        await self._progress.publish(StepStarted(step=ProgressStep.ENRICH_TRACKS, total=len(track_ids)))

        for i, chunk in enumerate(chunks, start=1):
            if stop_reason := await self._get_stop_reason(user_id, config):
                logger.info(
                    f"Enrichment stopped before batch {i}/{total_batches}: {stop_reason}",
                    extra={"batch": i, "total": total_batches, "stop_reason": stop_reason.value},
                )
                break

            until = datetime.now(UTC) + config.retry_after

            async with self._uow as uow:
                batch = await uow.tracks.claim_for_enrichment(chunk, until=until, missing_fields=missing_fields)

            tracks_done += len(chunk)
            # Held, or enriched, by another run: it pays them
            if not batch:
                continue

            try:
                enrichments = await self._track_enricher.enrich_tracks(batch, fields=config.fields)
            except (EnricherRateLimitExceededError, EnricherUnavailableError) as e:
                # Nothing answered: the next run may try them at once
                async with self._uow as uow:
                    await uow.tracks.release_for_enrichment([track.id for track in batch], until=until)

                raise TrackEnrichmentAbortedError(i, total_batches, enriched_count, reason=str(e)) from e
            except TrackEnrichmentError as e:
                # An expected batch failure, already explained by its message: no traceback
                logger.warning(
                    f"Enrichment batch {i}/{total_batches} failed: {e}", extra={"batch": i, "total": total_batches}
                )
                enriched_tracks: list[Track] = []
                last_failure = str(e)
            except Exception as e:
                logger.exception(
                    f"Enrichment batch {i}/{total_batches} failed", extra={"batch": i, "total": total_batches}
                )
                enriched_tracks = []
                last_failure = repr(e)
            else:
                enriched_tracks = self._apply_enrichments(batch, enrichments, config.fields)
                if not enriched_tracks:
                    logger.warning(
                        f"Enrichment batch {i}/{total_batches} returned no enrichment",
                        extra={"batch": i, "total": total_batches},
                    )
                    last_failure = "no enrichment returned"

            # Paid even when it failed: a batch saves its cost at once, with its tracks or alone, so a process killed
            # later in the run keeps it.
            usages = self._track_enricher.pop_usages()

            await self._progress.publish(
                StepAdvanced(step=ProgressStep.ENRICH_TRACKS, done=tracks_done, total=len(track_ids))
            )

            # The tracks of a failed batch stay held: they wait `retry_after` before their next try, not paid again
            # at each run
            if not enriched_tracks:
                if usages:
                    async with self._uow as uow:
                        await self._llm_usage.add_all(user_id, run_id, LLMOperation.ENRICH, usages, uow=uow)

                error_count += 1
                consecutive_failures += 1

                if consecutive_failures >= config.max_consecutive_failures:
                    raise TrackEnrichmentAbortedError(
                        i,
                        total_batches,
                        enriched_count,
                        reason=f"{consecutive_failures} batches failed in a row (last: {last_failure})",
                    )
                continue
            consecutive_failures = 0

            # One block per batch: a paid batch survives a later failure, and a run that resumes skips its tracks.
            # Accepted risk: this write failing (the database unreachable, the user deleted during the call), or the
            # process dying before it, loses the batch and its cost; its tracks are paid again after
            # `retry_after`, one batch at most.
            async with self._uow as uow:
                await uow.tracks.bulk_update(enriched_tracks, fields=config.fields)
                await uow.tracks.release_for_enrichment([track.id for track in enriched_tracks], until=until)
                await self._llm_usage.add_all(user_id, run_id, LLMOperation.ENRICH, usages, uow=uow)

            enriched_count += len(enriched_tracks)

            # Left out by the model or with no usable answer: those tracks wait `retry_after`, as a failed batch
            if skipped := len(batch) - len(enriched_tracks):
                logger.warning(
                    f"Enrichment batch {i}/{total_batches}: {skipped} track(s) skipped, left for a later run",
                    extra={"batch": i, "total": total_batches, "skipped": skipped},
                )

        await self._progress.publish(StepDone(step=ProgressStep.ENRICH_TRACKS))

        return EnrichTracksReport(
            enriched_count=enriched_count,
            error_count=error_count,
            not_found_count=not_found_count,
            stop_reason=stop_reason,
        )

    async def _get_stop_reason(
        self,
        user_id: uuid.UUID,
        config: EnrichTracksConfigInput,
    ) -> EnrichStopReason | None:
        now = datetime.now(UTC)

        if config.deadline is not None and now >= config.deadline:
            return EnrichStopReason.DEADLINE
        if config.default_budgets is None:
            return None

        try:
            async with self._uow:
                await self._llm_budget.check(user_id, config.default_budgets, now=now)
        except LLMBudgetExceededError:
            return EnrichStopReason.BUDGET

        return None

    def _apply_enrichments(
        self,
        batch: list[Track],
        enrichments: list[TrackEnrichment],
        fields: frozenset[EnrichField],
    ) -> list[Track]:
        enrichment_by_id = {e.track_id: e for e in enrichments}
        enriched_tracks = []

        for track in batch:
            if track.id not in enrichment_by_id:
                continue
            enrichment = enrichment_by_id[track.id]
            enriched = track

            # Genres and moods are mandatory: an empty answer is a failure, so the track stays eligible.
            if EnrichField.GENRE in fields:
                if enrichment.genres:
                    enriched = dataclasses.replace(enriched, genres=enrichment.genres)
                else:
                    logger.warning(
                        f"Enrichment returned no genres for {str(track)!r}", extra={"track_id": str(track.id)}
                    )

            if EnrichField.MOOD in fields:
                if enrichment.moods:
                    enriched = dataclasses.replace(enriched, moods=enrichment.moods)
                else:
                    logger.warning(
                        f"Enrichment returned no moods for {str(track)!r}", extra={"track_id": str(track.id)}
                    )

            # An empty locales list is an answer (no sung language); None means no usable answer.
            if EnrichField.LOCALE in fields and enrichment.locales is not None:
                enriched = dataclasses.replace(enriched, locales=enrichment.locales)

            if enriched is not track:
                enriched_tracks.append(enriched)

        return enriched_tracks
