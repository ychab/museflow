import uuid

from sqlalchemy import Date
from sqlalchemy import DateTime
from sqlalchemy import Uuid
from sqlalchemy import bindparam
from sqlalchemy import delete
from sqlalchemy import distinct
from sqlalchemy import exists
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import ARRAY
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
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def bulk_create(self, skips: list[TrackSkip]) -> int:
        rows = [TrackSkipModel.from_entity(skip) for skip in skips]

        # Arrays, for one SQL text whatever the number of skips: see TrackPlaySQLRepository.bulk_create
        new_skips = (
            func.unnest(
                bindparam("user_ids", [row.user_id for row in rows], type_=ARRAY(Uuid)),
                bindparam("track_ids", [row.track_id for row in rows], type_=ARRAY(Uuid)),
                bindparam("skipped_at", [row.skipped_at for row in rows], type_=ARRAY(DateTime(timezone=True))),
            )
            .table_valued("user_id", "track_id", "skipped_at")
            .render_derived()
        )
        stmt = (
            pg_insert(TrackSkipModel)
            .from_select(
                ["user_id", "track_id", "skipped_at"],
                select(new_skips.c.user_id, new_skips.c.track_id, new_skips.c.skipped_at),
            )
            .on_conflict_do_nothing(index_elements=["user_id", "track_id", "skipped_at"])
            .returning(TrackSkipModel.id)
        )

        return len((await self.session.execute(stmt)).all())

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
