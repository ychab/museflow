import uuid
from typing import Any
from typing import Final

from pydantic import TypeAdapter

from sqlalchemy import delete
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.ports.repositories.taste import TasteProfileRepository
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.value_objects.taste import ListeningPeriod
from museflow.domain.value_objects.taste import TasteProfileCheckpoint
from museflow.domain.value_objects.taste import TasteProfileData
from museflow.infrastructure.adapters.database.models.taste import TasteProfileModel


class TasteProfileSQLRepository(TasteProfileRepository):
    _ListeningPeriodsAdapter: Final[TypeAdapter[list[ListeningPeriod]]] = TypeAdapter(list[ListeningPeriod])

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_list(self, user_id: uuid.UUID, limit: int | None = None, offset: int = 0) -> list[TasteProfile]:
        stmt = (
            select(TasteProfileModel)
            .where(TasteProfileModel.user_id == user_id)
            # The ID breaks the ties: pages stay stable between two calls
            .order_by(TasteProfileModel.updated_at.desc(), TasteProfileModel.id)
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return [row.to_entity() for row in result.scalars()]

    async def count(self, user_id: uuid.UUID) -> int:
        stmt = select(func.count()).select_from(TasteProfileModel).where(TasteProfileModel.user_id == user_id)
        return (await self.session.execute(stmt)).scalar_one()

    async def get(self, user_id: uuid.UUID, name: str) -> TasteProfile | None:
        stmt = select(TasteProfileModel).where(
            TasteProfileModel.user_id == user_id,
            TasteProfileModel.name == name,
        )
        profile_db = (await self.session.execute(stmt)).scalar_one_or_none()
        return profile_db.to_entity() if profile_db else None

    async def get_latest(self, user_id: uuid.UUID) -> TasteProfile | None:
        stmt = (
            select(TasteProfileModel)
            .where(TasteProfileModel.user_id == user_id)
            .order_by(TasteProfileModel.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        profile_db = result.scalar_one_or_none()
        return profile_db.to_entity() if profile_db else None

    async def upsert(self, profile: TasteProfile) -> TasteProfile:
        stmt = pg_insert(TasteProfileModel).values(
            id=profile.id,
            name=profile.name,
            title=profile.title,
            user_id=profile.user_id,
            profile=profile.profile,
            profiler_metadata=profile.profiler_metadata,
            tracks_count=profile.tracks_count,
            logic_version=profile.logic_version,
            rated_only=profile.rated_only,
        )

        upsert_stmt = stmt.on_conflict_do_update(
            constraint="uq_museflow_taste_profile_user_name",
            set_={
                "title": stmt.excluded.title,
                "profile": stmt.excluded.profile,
                "profiler_metadata": stmt.excluded.profiler_metadata,
                "tracks_count": stmt.excluded.tracks_count,
                "logic_version": stmt.excluded.logic_version,
                "rated_only": stmt.excluded.rated_only,
                "status": TasteProfileStatus.FINISHED,
                "checkpoint_profile": None,
                "checkpoint_batch_index": None,
                "checkpoint_periods": None,
                "updated_at": func.now(),
            },
        ).returning(TasteProfileModel)

        profile_db = (await self.session.execute(upsert_stmt)).scalar_one()

        return profile_db.to_entity()

    async def delete(self, user_id: uuid.UUID, name: str) -> bool:
        stmt = (
            delete(TasteProfileModel)
            .where(TasteProfileModel.user_id == user_id, TasteProfileModel.name == name)
            .returning(TasteProfileModel.id)
        )
        result = await self.session.execute(stmt)
        deleted = result.scalar_one_or_none() is not None
        return deleted

    async def upsert_checkpoint(
        self,
        user_id: uuid.UUID,
        name: str,
        title: str,
        logic_version: str,
        profiler_metadata: dict[str, Any],
        tracks_count: int,
        rated_only: bool,
        profile_data: TasteProfileData,
        batch_index: int,
        periods: list[ListeningPeriod] | None,
    ) -> None:
        insert_stmt = pg_insert(TasteProfileModel).values(
            id=uuid.uuid4(),
            name=name,
            title=title,
            user_id=user_id,
            profile=profile_data,
            profiler_metadata=profiler_metadata,
            tracks_count=tracks_count,
            logic_version=logic_version,
            rated_only=rated_only,
            # Partial until the build ends: a new profile too, or the column default would call it finished
            status=TasteProfileStatus.BUILDING,
            checkpoint_profile=profile_data,
            checkpoint_batch_index=batch_index,
            checkpoint_periods=(
                self._ListeningPeriodsAdapter.dump_python(periods, mode="json") if periods is not None else None
            ),
        )
        upsert_stmt = insert_stmt.on_conflict_do_update(
            constraint="uq_museflow_taste_profile_user_name",
            set_={
                "title": insert_stmt.excluded.title,
                "profile": insert_stmt.excluded.profile,
                "profiler_metadata": insert_stmt.excluded.profiler_metadata,
                "tracks_count": insert_stmt.excluded.tracks_count,
                "logic_version": insert_stmt.excluded.logic_version,
                "rated_only": insert_stmt.excluded.rated_only,
                "status": insert_stmt.excluded.status,
                "checkpoint_profile": insert_stmt.excluded.checkpoint_profile,
                "checkpoint_batch_index": insert_stmt.excluded.checkpoint_batch_index,
                "checkpoint_periods": func.coalesce(
                    insert_stmt.excluded.checkpoint_periods, TasteProfileModel.checkpoint_periods
                ),
                "updated_at": func.now(),
            },
        )
        await self.session.execute(upsert_stmt)

    async def get_checkpoint(self, user_id: uuid.UUID, name: str) -> TasteProfileCheckpoint | None:
        stmt = select(
            TasteProfileModel.checkpoint_profile,
            TasteProfileModel.checkpoint_batch_index,
            TasteProfileModel.checkpoint_periods,
        ).where(
            TasteProfileModel.user_id == user_id,
            TasteProfileModel.name == name,
            TasteProfileModel.checkpoint_batch_index.isnot(None),
        )
        row = (await self.session.execute(stmt)).one_or_none()
        if row is None or row.checkpoint_profile is None or row.checkpoint_periods is None:
            return None

        return TasteProfileCheckpoint(
            profile=row.checkpoint_profile,
            batch_index=row.checkpoint_batch_index,
            periods=self._ListeningPeriodsAdapter.validate_python(row.checkpoint_periods),
        )
