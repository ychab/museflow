import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import pytest

from museflow.application.inputs.enrich import EnrichTracksConfigInput
from museflow.application.outputs.progress import StepAdvanced
from museflow.application.outputs.progress import StepDone
from museflow.application.outputs.progress import StepStarted
from museflow.application.use_cases.track_enrich import EnrichTracksReport
from museflow.application.use_cases.track_enrich import EnrichTracksUseCase
from museflow.domain.entities.track import Track
from museflow.domain.entities.user import User
from museflow.domain.enums import EnrichField
from museflow.domain.enums import EnrichStopReason
from museflow.domain.enums import GenreTag
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import MoodTag
from museflow.domain.enums import ProgressStep
from museflow.domain.exceptions import EnricherRateLimitExceededError
from museflow.domain.exceptions import EnricherUnavailableError
from museflow.domain.exceptions import TrackEnrichmentAbortedError
from museflow.domain.exceptions import TrackEnrichmentError
from museflow.domain.value_objects.track import TrackEnrichment

from tests.unit.factories.entities.track import TrackFactory
from tests.unit.factories.value_objects.llm import LLMUsageFactory
from tests.unit.factories.value_objects.track import TrackEnrichmentFactory


class TestEnrichTracksUseCase:
    @pytest.fixture
    def use_case(
        self,
        mock_uow: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
        mock_progress: mock.AsyncMock,
    ) -> EnrichTracksUseCase:
        return EnrichTracksUseCase(uow=mock_uow, track_enricher=mock_enricher, progress=mock_progress)

    async def test__no_tracks__returns_zero_counts(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        mock_track_repository.rank_for_enrichment.return_value = []

        result = await use_case.enrich(user.id, EnrichTracksConfigInput())

        assert result == EnrichTracksReport(enriched_count=0, error_count=0)
        mock_enricher.enrich_tracks.assert_not_awaited()

    async def test__nominal__enriches_all_tracks(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        tracks = TrackFactory.batch(3)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.return_value = tracks
        enrichments = [TrackEnrichmentFactory.build(track_id=t.id) for t in tracks]
        mock_enricher.enrich_tracks.return_value = enrichments

        with caplog.at_level(logging.WARNING):
            result = await use_case.enrich(user.id, EnrichTracksConfigInput())

        assert result == EnrichTracksReport(enriched_count=3, error_count=0)
        # A complete batch says nothing
        assert caplog.records == []
        mock_track_repository.bulk_update.assert_awaited_once()
        mock_track_repository.rank_for_enrichment.assert_awaited_once_with(
            user.id, missing_fields=frozenset(EnrichField), fingerprints=None, limit=None
        )

    async def test__force__disables_unenriched_only_filter(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        mock_track_repository.rank_for_enrichment.return_value = []

        await use_case.enrich(user.id, EnrichTracksConfigInput(force=True))

        mock_track_repository.rank_for_enrichment.assert_awaited_once_with(
            user.id, missing_fields=None, fingerprints=None, limit=None
        )

    async def test__limit__forwarded_to_repository(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        mock_track_repository.rank_for_enrichment.return_value = []

        await use_case.enrich(user.id, EnrichTracksConfigInput(limit=50))

        mock_track_repository.rank_for_enrichment.assert_awaited_once_with(
            user.id, missing_fields=frozenset(EnrichField), fingerprints=None, limit=50
        )

    async def test__enricher_call__runs_outside_any_block(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(4)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.side_effect = [tracks[:2], tracks[2:]]
        blocks_open: list[bool] = []

        async def enrich_tracks(batch: list[Track], fields: frozenset[EnrichField]) -> list[TrackEnrichment]:
            blocks_open.append(mock_uow.block_open)
            return [TrackEnrichmentFactory.build(track_id=t.id) for t in batch]

        mock_enricher.enrich_tracks.side_effect = enrich_tracks

        await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=2))

        assert blocks_open == [False, False]
        # The read block, then per batch a block that claims its tracks and one that saves them, paid, on its own
        assert mock_uow.__aenter__.await_count == 5

    async def test__batch_splitting__calls_enricher_once_per_batch(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(5)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.side_effect = [tracks[:2], tracks[2:4], tracks[4:]]
        mock_enricher.enrich_tracks.side_effect = lambda batch, fields: [
            TrackEnrichmentFactory.build(track_id=t.id) for t in batch
        ]

        await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=2))

        assert mock_enricher.enrich_tracks.await_count == 3  # ceil(5/2) = 3

    async def test__enricher_error__increments_error_count_and_continues(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
        mock_progress: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(4)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.side_effect = [tracks[:2], tracks[2:]]

        mock_enricher.enrich_tracks.side_effect = [
            RuntimeError("OpenRouter 503"),
            [TrackEnrichmentFactory.build(track_id=t.id) for t in tracks[2:]],
        ]

        result = await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=2))

        assert result.error_count == 1
        assert result.enriched_count == 2
        # A failed batch moves the progress on too: its tracks were gone through
        assert [call.args[0] for call in mock_progress.publish.await_args_list] == [
            StepStarted(step=ProgressStep.ENRICH_TRACKS, total=4),
            StepAdvanced(step=ProgressStep.ENRICH_TRACKS, done=2, total=4),
            StepAdvanced(step=ProgressStep.ENRICH_TRACKS, done=4, total=4),
            StepDone(step=ProgressStep.ENRICH_TRACKS),
        ]

    async def test__enricher_error__batch_cost_saved_alone(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_track_repository: mock.AsyncMock,
        mock_llm_usage_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(4)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.side_effect = [tracks[:2], tracks[2:]]
        # A reply the enricher rejected was billed all the same
        failed_usage, enriched_usage = LLMUsageFactory.batch(2)
        mock_enricher.pop_usages.side_effect = [[failed_usage], [enriched_usage], []]
        mock_enricher.enrich_tracks.side_effect = [
            TrackEnrichmentError("Invalid enrichment response"),
            [TrackEnrichmentFactory.build(track_id=t.id) for t in tracks[2:]],
        ]

        await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=2))

        mock_track_repository.bulk_update.assert_awaited_once()
        assert [
            [record.usage for record in call.args[0]]
            for call in mock_llm_usage_repository.bulk_accumulate.call_args_list
        ] == [[failed_usage], [enriched_usage]]

    @pytest.mark.parametrize(
        ("error", "expected_message", "expected_traceback"),
        [
            pytest.param(
                TrackEnrichmentError("Invalid enrichment response: LLM response truncated (length)"),
                "Enrichment batch 1/2 failed: Invalid enrichment response: LLM response truncated (length)",
                False,
                id="batch_failure",
            ),
            pytest.param(RuntimeError("boom"), "Enrichment batch 1/2 failed", True, id="unexpected"),
        ],
    )
    async def test__enricher_error__logs_traceback_for_unexpected_only(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
        error: Exception,
        expected_message: str,
        expected_traceback: bool,
    ) -> None:
        tracks = TrackFactory.batch(2)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.side_effect = [tracks[:1], tracks[1:]]
        mock_enricher.enrich_tracks.side_effect = [error, [TrackEnrichmentFactory.build(track_id=tracks[1].id)]]

        with caplog.at_level(logging.WARNING):
            await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=1))

        record = next(r for r in caplog.records if r.message == expected_message)
        assert (record.exc_info is not None) is expected_traceback

    @pytest.mark.parametrize(
        "error",
        [
            pytest.param(EnricherUnavailableError("Insufficient credits"), id="unavailable"),
            pytest.param(EnricherRateLimitExceededError("Insufficient credits"), id="rate_limit"),
        ],
    )
    async def test__enricher_unavailable__aborts_and_keeps_saved_batches(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_llm_usage_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
        error: Exception,
    ) -> None:
        tracks = TrackFactory.batch(6)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.side_effect = [tracks[:2], tracks[2:4], tracks[4:]]
        # The first batch's cost, then what the aborted batch was billed before it failed.
        batch_usage, abort_usage = LLMUsageFactory.batch(2)
        mock_enricher.pop_usages.side_effect = [[batch_usage], [abort_usage]]
        mock_enricher.enrich_tracks.side_effect = [
            [TrackEnrichmentFactory.build(track_id=t.id) for t in tracks[:2]],
            error,
        ]

        with pytest.raises(TrackEnrichmentAbortedError, match="Insufficient credits") as exc_info:
            await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=2))

        assert (exc_info.value.batch_index, exc_info.value.total_batches) == (2, 3)
        assert exc_info.value.enriched_count == 2
        assert mock_enricher.enrich_tracks.await_count == 2
        mock_track_repository.bulk_update.assert_awaited_once()
        [batch_record], [abort_record] = [
            call.args[0] for call in mock_llm_usage_repository.bulk_accumulate.call_args_list
        ]
        assert (batch_record.operation, batch_record.usage) == (LLMOperation.ENRICH, batch_usage)
        assert (abort_record.operation, abort_record.usage) == (LLMOperation.ENRICH, abort_usage)
        assert batch_record.run_id == abort_record.run_id

    async def test__consecutive_failures__abort_at_threshold(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(5)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.side_effect = [tracks[:1], tracks[1:2], tracks[2:3]]
        mock_enricher.enrich_tracks.side_effect = [[], [], TrackEnrichmentError("Flagged"), []]

        with pytest.raises(TrackEnrichmentAbortedError) as exc_info:
            await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=1, max_consecutive_failures=3))

        assert exc_info.value.reason == "3 batches failed in a row (last: Flagged)"
        assert (exc_info.value.batch_index, exc_info.value.total_batches) == (3, 5)
        assert mock_enricher.enrich_tracks.await_count == 3

    @pytest.mark.parametrize(
        ("last_outcome", "expected_last"),
        [
            pytest.param([], "no enrichment returned", id="empty"),
            pytest.param(RuntimeError("boom"), "RuntimeError('boom')", id="unexpected"),
        ],
    )
    async def test__consecutive_failures__reason_names_the_last_failure(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
        last_outcome: list[TrackEnrichment] | Exception,
        expected_last: str,
    ) -> None:
        tracks = TrackFactory.batch(2)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.side_effect = [tracks[:1], tracks[1:]]
        mock_enricher.enrich_tracks.side_effect = [TrackEnrichmentError("Flagged"), last_outcome]

        with pytest.raises(TrackEnrichmentAbortedError) as exc_info:
            await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=1, max_consecutive_failures=2))

        assert exc_info.value.reason == f"2 batches failed in a row (last: {expected_last})"

    async def test__consecutive_failures__reset_by_a_successful_batch(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(5)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.side_effect = [tracks[i : i + 1] for i in range(5)]
        mock_enricher.enrich_tracks.side_effect = [
            [],
            TrackEnrichmentError("Flagged"),
            [TrackEnrichmentFactory.build(track_id=tracks[2].id)],
            [],
            [],
        ]

        result = await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=1, max_consecutive_failures=3))

        assert result == EnrichTracksReport(enriched_count=1, error_count=4)

    async def test__empty_enricher_result__counted_as_error_not_enriched(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(3)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.return_value = tracks
        mock_enricher.enrich_tracks.return_value = []

        result = await use_case.enrich(user.id, EnrichTracksConfigInput())

        assert result == EnrichTracksReport(enriched_count=0, error_count=1)
        mock_track_repository.bulk_update.assert_not_awaited()

    async def test__partial_enricher_result__counts_only_returned_tracks(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        tracks = TrackFactory.batch(3)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.return_value = tracks
        mock_enricher.enrich_tracks.return_value = [TrackEnrichmentFactory.build(track_id=tracks[0].id)]

        with caplog.at_level(logging.WARNING):
            result = await use_case.enrich(user.id, EnrichTracksConfigInput())

        assert result == EnrichTracksReport(enriched_count=1, error_count=0)
        mock_track_repository.bulk_update.assert_awaited_once()
        assert "Enrichment batch 1/1: 2 track(s) skipped, left for a later run" in caplog.messages

    async def test__genres__written_directly_to_update(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        track = TrackFactory.build()
        mock_track_repository.rank_for_enrichment.return_value = [track.id]
        mock_track_repository.claim_for_enrichment.return_value = [track]
        mock_enricher.enrich_tracks.return_value = [
            TrackEnrichmentFactory.build(
                track_id=track.id,
                genres=[GenreTag.HIP_HOP, GenreTag.RAP, GenreTag.AFRO_RAP],
                moods=["chill"],
                locales=["fr"],
            )
        ]

        await use_case.enrich(user.id, EnrichTracksConfigInput())

        call_args = mock_track_repository.bulk_update.call_args
        tracks_arg = call_args[0][0]
        fields_arg = call_args.kwargs["fields"]
        assert fields_arg == frozenset(EnrichField)
        assert len(tracks_arg) == 1
        assert tracks_arg[0].genres == [GenreTag.HIP_HOP, GenreTag.RAP, GenreTag.AFRO_RAP]
        assert tracks_arg[0].locales == ["fr"]

    async def test__locales_only__only_locales_written_and_existing_genres_preserved(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        track = TrackFactory.build(genres=[GenreTag.HIP_HOP], moods=["chill"])
        mock_track_repository.rank_for_enrichment.return_value = [track.id]
        mock_track_repository.claim_for_enrichment.return_value = [track]
        mock_enricher.enrich_tracks.return_value = [TrackEnrichmentFactory.build(track_id=track.id, locales=["fr"])]

        await use_case.enrich(user.id, EnrichTracksConfigInput(fields=frozenset({EnrichField.LOCALE})))

        call_args = mock_track_repository.bulk_update.call_args
        tracks_arg = call_args[0][0]
        fields_arg = call_args.kwargs["fields"]
        assert fields_arg == frozenset({EnrichField.LOCALE})
        assert tracks_arg[0].genres == [GenreTag.HIP_HOP]
        assert tracks_arg[0].locales == ["fr"]

    async def test__locales_only__missing_fields_filter_uses_only_locales(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        mock_track_repository.rank_for_enrichment.return_value = []

        await use_case.enrich(user.id, EnrichTracksConfigInput(fields=frozenset({EnrichField.LOCALE})))

        mock_track_repository.rank_for_enrichment.assert_awaited_once_with(
            user.id, missing_fields=frozenset({EnrichField.LOCALE}), fingerprints=None, limit=None
        )

    async def test__genre_only__locales_field_not_written(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        track = TrackFactory.build(locales=["en"])
        mock_track_repository.rank_for_enrichment.return_value = [track.id]
        mock_track_repository.claim_for_enrichment.return_value = [track]
        mock_enricher.enrich_tracks.return_value = [
            TrackEnrichmentFactory.build(track_id=track.id, genres=[GenreTag.HIP_HOP])
        ]

        await use_case.enrich(user.id, EnrichTracksConfigInput(fields=frozenset({EnrichField.GENRE})))

        call_args = mock_track_repository.bulk_update.call_args
        tracks_arg = call_args[0][0]
        fields_arg = call_args.kwargs["fields"]
        assert fields_arg == frozenset({EnrichField.GENRE})
        assert tracks_arg[0].genres == [GenreTag.HIP_HOP]
        assert tracks_arg[0].locales == ["en"]  # unchanged

    async def test__empty_locales__written_and_counted(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        track = TrackFactory.build(locales=None)
        mock_track_repository.rank_for_enrichment.return_value = [track.id]
        mock_track_repository.claim_for_enrichment.return_value = [track]
        mock_enricher.enrich_tracks.return_value = [TrackEnrichmentFactory.build(track_id=track.id, locales=[])]

        result = await use_case.enrich(user.id, EnrichTracksConfigInput(fields=frozenset({EnrichField.LOCALE})))

        assert result == EnrichTracksReport(enriched_count=1, error_count=0)
        tracks_arg = mock_track_repository.bulk_update.call_args[0][0]
        assert tracks_arg[0].locales == []

    async def test__empty_genres__not_applied_but_other_fields_are(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        track = TrackFactory.build(genres=[GenreTag.HIP_HOP])
        mock_track_repository.rank_for_enrichment.return_value = [track.id]
        mock_track_repository.claim_for_enrichment.return_value = [track]
        mock_enricher.enrich_tracks.return_value = [
            TrackEnrichmentFactory.build(track_id=track.id, genres=[], moods=[MoodTag.CHILL], locales=["fr"])
        ]

        with caplog.at_level(logging.WARNING):
            result = await use_case.enrich(user.id, EnrichTracksConfigInput())

        assert result == EnrichTracksReport(enriched_count=1, error_count=0)
        tracks_arg = mock_track_repository.bulk_update.call_args[0][0]
        assert tracks_arg[0].genres == [GenreTag.HIP_HOP]
        assert tracks_arg[0].moods == [MoodTag.CHILL]
        assert tracks_arg[0].locales == ["fr"]
        assert f"Enrichment returned no genres for '{track}'" in caplog.messages

    async def test__empty_moods_and_missing_locales__nothing_applied_and_not_counted(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        track = TrackFactory.build()
        mock_track_repository.rank_for_enrichment.return_value = [track.id]
        mock_track_repository.claim_for_enrichment.return_value = [track]
        mock_enricher.enrich_tracks.return_value = [
            TrackEnrichmentFactory.build(track_id=track.id, moods=[], locales=None)
        ]

        with caplog.at_level(logging.WARNING):
            result = await use_case.enrich(
                user.id, EnrichTracksConfigInput(fields=frozenset({EnrichField.MOOD, EnrichField.LOCALE}))
            )

        assert result == EnrichTracksReport(enriched_count=0, error_count=1)
        mock_track_repository.bulk_update.assert_not_awaited()
        assert f"Enrichment returned no moods for '{track}'" in caplog.messages

    async def test__claim__held_by_another_run__skipped(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(2)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.return_value = []

        result = await use_case.enrich(user.id, EnrichTracksConfigInput())

        assert result == EnrichTracksReport(enriched_count=0, error_count=0)
        mock_enricher.enrich_tracks.assert_not_awaited()

    async def test__enricher_unavailable__releases_the_batch(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(2)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.return_value = tracks
        mock_enricher.enrich_tracks.side_effect = EnricherUnavailableError("Service unavailable")

        with pytest.raises(TrackEnrichmentAbortedError):
            await use_case.enrich(user.id, EnrichTracksConfigInput())

        mock_track_repository.release_for_enrichment.assert_awaited_once_with(
            [track.id for track in tracks],
            until=mock_track_repository.claim_for_enrichment.await_args.kwargs["until"],
        )

    async def test__failed_batch__stays_claimed(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        tracks = TrackFactory.batch(2)
        mock_track_repository.rank_for_enrichment.return_value = [track.id for track in tracks]
        mock_track_repository.claim_for_enrichment.return_value = tracks
        mock_enricher.enrich_tracks.side_effect = TrackEnrichmentError("Flagged")

        await use_case.enrich(user.id, EnrichTracksConfigInput())

        mock_track_repository.release_for_enrichment.assert_not_awaited()

    async def test__deadline__passed__stops_before_the_batch(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_track_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        mock_track_repository.rank_for_enrichment.return_value = [TrackFactory.build().id]

        result = await use_case.enrich(
            user.id, EnrichTracksConfigInput(deadline=datetime.now(UTC) - timedelta(seconds=1))
        )

        assert result == EnrichTracksReport(enriched_count=0, error_count=0, stop_reason=EnrichStopReason.DEADLINE)
        mock_track_repository.claim_for_enrichment.assert_not_awaited()
        mock_enricher.enrich_tracks.assert_not_awaited()

    async def test__budgets__spent__stops_before_the_batch(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        mock_track_repository: mock.AsyncMock,
        mock_llm_usage_repository: mock.AsyncMock,
        mock_enricher: mock.AsyncMock,
    ) -> None:
        mock_track_repository.rank_for_enrichment.return_value = [TrackFactory.build().id]
        mock_llm_usage_repository.sum_cost.return_value = Decimal(1)

        result = await use_case.enrich(
            user.id, EnrichTracksConfigInput(default_budgets={LLMBudgetPeriod.WEEK: Decimal(1)})
        )

        assert result == EnrichTracksReport(enriched_count=0, error_count=0, stop_reason=EnrichStopReason.BUDGET)
        assert mock_llm_usage_repository.sum_cost.await_args.args[0] == user.id
        mock_enricher.enrich_tracks.assert_not_awaited()
