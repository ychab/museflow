import itertools
import uuid
from typing import Final

from sqlalchemy import Date
from sqlalchemy import delete
from sqlalchemy import distinct
from sqlalchemy import exists
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.ports.repositories.track_skip import TrackSkipRepository
from museflow.domain.value_objects.track import TrackRejection
from museflow.domain.value_objects.track import TrackRejectionRule
from museflow.domain.value_objects.track import TrackSkip
from museflow.infrastructure.adapters.database.models.track import TrackModel
from museflow.infrastructure.adapters.database.models.track import TrackSkipModel
from museflow.infrastructure.adapters.database.models.track import UserTrackModel


class TrackSkipSQLRepository(TrackSkipRepository):
    # asyncpg refuses a statement with more parameters than this; a skip takes 3 (user, track, time)
    _MAX_PARAMETERS: Final[int] = 32_767
    _CHUNK_SIZE: Final[int] = _MAX_PARAMETERS // 3

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def bulk_create(self, skips: list[TrackSkip]) -> int:
        created = 0

        rows = [TrackSkipModel.from_entity(skip) for skip in skips]

        for chunk in itertools.batched(rows, self._CHUNK_SIZE, strict=False):
            stmt = (
                pg_insert(TrackSkipModel)
                .values(
                    [{"user_id": row.user_id, "track_id": row.track_id, "skipped_at": row.skipped_at} for row in chunk]
                )
                .on_conflict_do_nothing(index_elements=["user_id", "track_id", "skipped_at"])
                .returning(TrackSkipModel.id)
            )
            created += len((await self.session.execute(stmt)).all())

        return created

    async def get_rejections(
        self,
        user_id: uuid.UUID,
        rule: TrackRejectionRule,
        fingerprints: list[str] | None = None,
        limit: int | None = None,
    ) -> list[TrackRejection]:
        skips = func.count().label("skips")
        # Days in UTC, as the provider dates the listens: the same whatever the session's time zone
        days = func.count(distinct(func.timezone("UTC", TrackSkipModel.skipped_at).cast(Date))).label("days")
        in_library = exists().where(
            UserTrackModel.user_id == TrackSkipModel.user_id,
            UserTrackModel.track_id == TrackSkipModel.track_id,
        )

        stmt = (
            select(TrackModel, skips, days)
            .join(TrackModel, TrackModel.id == TrackSkipModel.track_id)
            .where(TrackSkipModel.user_id == user_id, ~in_library)
            .group_by(TrackModel.id)
            .having(skips >= rule.min_skips, days >= rule.min_days)
            .order_by(skips.desc(), days.desc(), TrackModel.fingerprint)
            .limit(limit)
        )
        if fingerprints is not None:
            stmt = stmt.where(TrackModel.fingerprint.in_(fingerprints))

        rows = (await self.session.execute(stmt)).all()

        return [
            TrackRejection(track=track.to_entity(), skips=skip_count, days=day_count)
            for track, skip_count, day_count in rows
        ]

    async def purge(self, user_id: uuid.UUID) -> None:
        await self.session.execute(delete(TrackSkipModel).where(TrackSkipModel.user_id == user_id))
