from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.enrich import EnrichTracksJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_enrich_queue import queue_track_enrichment
from museflow.domain.entities.user import User
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTag
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import MoodTag
from museflow.domain.exceptions import JobAlreadyActiveError
from museflow.domain.exceptions import TrackEnrichmentNoTrackError
from museflow.infrastructure.adapters.database.models import JobModel

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.track import TrackModelFactory


class TestQueueTrackEnrichment:
    async def test__nominal(self, user: User, uow: UnitOfWorkPort) -> None:
        await TrackModelFactory.create_async(user_id=user.id)
        job_in = EnrichTracksJobInput(fields=frozenset({EnrichField.MOOD, EnrichField.GENRE}))

        job = await queue_track_enrichment(user=user, job_in=job_in, default_budgets={}, uow=uow)

        assert job.kind == JobKind.TRACK_ENRICH
        assert job.status == JobStatus.PENDING
        assert job.input == {"fields": ["genre", "mood"], "reset": False}
        async with uow:
            assert await uow.jobs.get(user.id, job.id) == job

    async def test__reset(self, user: User, uow: UnitOfWorkPort, async_session_db: AsyncSession) -> None:
        track_db = await TrackModelFactory.create_async(user_id=user.id, genres=[GenreTag.JAZZ], moods=[MoodTag.CHILL])
        job_in = EnrichTracksJobInput(fields=frozenset({EnrichField.GENRE}), reset=True)

        job = await queue_track_enrichment(user=user, job_in=job_in, default_budgets={}, uow=uow)

        assert job.input == {"fields": ["genre"], "reset": True}
        await async_session_db.refresh(track_db)
        assert (track_db.genres, track_db.moods) == ([], [MoodTag.CHILL])

    async def test__no_reset__tags_kept(self, user: User, uow: UnitOfWorkPort, async_session_db: AsyncSession) -> None:
        track_db = await TrackModelFactory.create_async(user_id=user.id, genres=[GenreTag.JAZZ])

        await queue_track_enrichment(user=user, job_in=EnrichTracksJobInput(), default_budgets={}, uow=uow)

        await async_session_db.refresh(track_db)
        assert track_db.genres == [GenreTag.JAZZ]

    async def test__reset__already_active__tags_kept(
        self,
        user: User,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
    ) -> None:
        await JobModelFactory.create_async(
            user_id=user.id,
            kind=JobKind.TRACK_ENRICH,
            status=JobStatus.RUNNING,
            input=EnrichTracksJobInput().model_dump(mode="json"),
        )
        track_db = await TrackModelFactory.create_async(user_id=user.id, genres=[GenreTag.JAZZ])

        with pytest.raises(JobAlreadyActiveError):
            await queue_track_enrichment(
                user=user, job_in=EnrichTracksJobInput(reset=True), default_budgets={}, uow=uow
            )

        await async_session_db.refresh(track_db)
        assert track_db.genres == [GenreTag.JAZZ]

    async def test__already_active(self, user: User, uow: UnitOfWorkPort) -> None:
        await JobModelFactory.create_async(
            user_id=user.id,
            kind=JobKind.TRACK_ENRICH,
            status=JobStatus.RUNNING,
            input=EnrichTracksJobInput().model_dump(mode="json"),
        )

        with pytest.raises(JobAlreadyActiveError):
            await queue_track_enrichment(user=user, job_in=EnrichTracksJobInput(), default_budgets={}, uow=uow)

    async def test__other_kind_active(self, user: User, uow: UnitOfWorkPort) -> None:
        # One job of each kind at a time: an import running does not hold the enrichment back
        await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)
        await TrackModelFactory.create_async(user_id=user.id)

        job = await queue_track_enrichment(user=user, job_in=EnrichTracksJobInput(), default_budgets={}, uow=uow)

        assert job.input == {"fields": ["genre", "locale", "mood"], "reset": False}

    async def test__no_track_to_enrich(self, user: User, uow: UnitOfWorkPort, async_session_db: AsyncSession) -> None:
        await TrackModelFactory.create_async(
            user_id=user.id, genres=[GenreTag.JAZZ], moods=[MoodTag.CHILL], locales=[]
        )

        with pytest.raises(TrackEnrichmentNoTrackError):
            await queue_track_enrichment(user=user, job_in=EnrichTracksJobInput(), default_budgets={}, uow=uow)

        assert (await async_session_db.execute(select(func.count()).select_from(JobModel))).scalar_one() == 0
