import io

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.enrich import EnrichTracksConfigInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_enrich import EnrichTracksUseCase
from museflow.domain.entities.user import User
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTag
from museflow.domain.enums import LLMOperation
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models.llm import LLMUsageModel
from museflow.infrastructure.adapters.enrichers.openrouter.client import OpenRouterTrackEnricherAdapter
from museflow.infrastructure.adapters.progress.rich import RichProgressAdapter

from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory


@pytest.mark.wiremock("openrouter")
class TestEnrichTracksUseCase:
    @pytest.fixture
    def use_case(
        self,
        uow: UnitOfWorkPort,
        openrouter_enricher: OpenRouterTrackEnricherAdapter,
        progress: RichProgressAdapter,
    ) -> EnrichTracksUseCase:
        return EnrichTracksUseCase(uow=uow, track_enricher=openrouter_enricher, progress=progress)

    async def test__nominal(
        self,
        use_case: EnrichTracksUseCase,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        user: User,
        progress_output: io.StringIO,
    ) -> None:
        track_db = await TrackModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=user.id, track_id=track_db.id)

        result = await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=10))

        assert result.enriched_count == 1
        assert result.error_count == 0
        assert "✓ Tracks enriched     1 track(s)" in progress_output.getvalue()

        async with uow:
            [user_track] = await uow.tracks.get_list(user_id=user.id)
        assert user_track.track.id == track_db.id
        assert user_track.track.genres == [GenreTag.FOLK, GenreTag.INDIE_FOLK]
        assert user_track.track.moods == ["chill"]

        row = (await async_session_db.execute(select(LLMUsageModel))).scalar_one()
        assert (row.user_id, row.operation, row.step, row.calls) == (user.id, LLMOperation.ENRICH, "enricher", 1)
        # Done: free for a later run
        stmt = select(TrackModel.enrich_retry_at).where(TrackModel.id == track_db.id)
        assert (await async_session_db.execute(stmt)).scalar_one() is None

    async def test__shared_track__paid_once(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        async_session_db: AsyncSession,
    ) -> None:
        track_db = await TrackModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=user.id, track_id=track_db.id)
        other_user_track_db = await UserTrackModelFactory.create_async(track_id=track_db.id)

        await use_case.enrich(user.id, EnrichTracksConfigInput(fields=frozenset({EnrichField.GENRE})))
        result = await use_case.enrich(
            other_user_track_db.user_id, EnrichTracksConfigInput(fields=frozenset({EnrichField.GENRE}))
        )

        assert result.enriched_count == 0
        assert (await async_session_db.execute(select(LLMUsageModel.user_id))).scalars().all() == [user.id]

    async def test__several_batches__one_usage_row(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        async_session_db: AsyncSession,
    ) -> None:
        for _ in range(2):
            await UserTrackModelFactory.create_async(user_id=user.id)

        await use_case.enrich(user.id, EnrichTracksConfigInput(batch_size=1))

        row = (await async_session_db.execute(select(LLMUsageModel))).scalar_one()
        assert row.calls == 2

    async def test__fingerprints__only_those_tracks(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        async_session_db: AsyncSession,
    ) -> None:
        sample_db, other_db, foreign_db = [await TrackModelFactory.create_async() for _ in range(3)]
        await UserTrackModelFactory.create_async(user_id=user.id, track_id=sample_db.id)
        await UserTrackModelFactory.create_async(user_id=user.id, track_id=other_db.id)
        # Another user's, which this one can't pay for
        await UserTrackModelFactory.create_async(track_id=foreign_db.id)

        result = await use_case.enrich(
            user.id,
            EnrichTracksConfigInput(fingerprints=[sample_db.fingerprint, foreign_db.fingerprint, "unknown"]),
        )

        assert (result.enriched_count, result.not_found_count) == (1, 2)
        rows = (await async_session_db.execute(select(TrackModel.id, TrackModel.genres))).all()
        assert [track_id for track_id, genres in rows if genres] == [sample_db.id]

    async def test__unenriched_only__skips_already_enriched(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
    ) -> None:
        await UserTrackModelFactory.create_async(
            user_id=user.id, genres=["hip-hop"], moods=["energetic"], locales=["en"]
        )
        await UserTrackModelFactory.create_async(user_id=user.id, genres=[], moods=[])

        result = await use_case.enrich(user.id, EnrichTracksConfigInput())

        assert result.enriched_count == 1

    async def test__locales_only__preserves_existing_genres_and_updates_locales(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        uow: UnitOfWorkPort,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, genres=["hip-hop"], moods=["energetic"])

        result = await use_case.enrich(
            user.id, EnrichTracksConfigInput(batch_size=10, fields=frozenset({EnrichField.LOCALE}))
        )

        assert result.enriched_count == 1
        async with uow:
            [user_track] = await uow.tracks.get_list(user_id=user.id)
        track = user_track.track
        assert track.genres == [GenreTag.HIP_HOP]
        assert track.locales == ["fr"]

    async def test__genre_only__updates_genres_and_leaves_locales_null(
        self,
        use_case: EnrichTracksUseCase,
        user: User,
        uow: UnitOfWorkPort,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id)

        result = await use_case.enrich(
            user.id, EnrichTracksConfigInput(batch_size=10, fields=frozenset({EnrichField.GENRE}))
        )

        assert result.enriched_count == 1
        async with uow:
            [user_track] = await uow.tracks.get_list(user_id=user.id)
        track = user_track.track
        assert track.genres == [GenreTag.FOLK, GenreTag.INDIE_FOLK]
        assert track.locales is None
