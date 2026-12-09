import uuid

from sqlalchemy import delete
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.ports.repositories.blacklist import BlacklistRepository
from museflow.domain.entities.blacklist import BlacklistedArtist
from museflow.domain.entities.blacklist import BlacklistedTrack
from museflow.domain.value_objects.blacklist import UserBlacklist
from museflow.infrastructure.adapters.database.models.blacklist import BlacklistedArtistModel
from museflow.infrastructure.adapters.database.models.blacklist import BlacklistedTrackModel


class BlacklistSQLRepository(BlacklistRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add_artist(self, user_id: uuid.UUID, artist_name: str) -> BlacklistedArtist:
        # Built first, so that its rules refuse a bad name before any write, and the fingerprint is the entity's
        artist = BlacklistedArtist(id=uuid.uuid4(), user_id=user_id, artist_name=artist_name)

        insert_stmt = pg_insert(BlacklistedArtistModel).values(
            id=artist.id,
            user_id=artist.user_id,
            artist_name=artist.artist_name,
            fingerprint=artist.fingerprint,
        )
        # A duplicate keeps the stored spelling: the update writes the row back as it is, where DO NOTHING would
        # return no row
        upsert_stmt = insert_stmt.on_conflict_do_update(
            index_elements=["user_id", "fingerprint"],
            set_={"artist_name": BlacklistedArtistModel.artist_name},
        ).returning(BlacklistedArtistModel)

        row = (await self.session.execute(upsert_stmt)).scalar_one()

        return row.to_entity()

    async def add_track(self, user_id: uuid.UUID, name: str, artist_name: str) -> BlacklistedTrack:
        # Built first, so that its rules refuse a bad name before any write, and the fingerprint is the entity's
        track = BlacklistedTrack(id=uuid.uuid4(), user_id=user_id, name=name, artist_name=artist_name)

        insert_stmt = pg_insert(BlacklistedTrackModel).values(
            id=track.id,
            user_id=track.user_id,
            name=track.name,
            artist_name=track.artist_name,
            fingerprint=track.fingerprint,
        )
        # A duplicate keeps the stored spelling: the update writes the row back as it is, where DO NOTHING would
        # return no row
        upsert_stmt = insert_stmt.on_conflict_do_update(
            index_elements=["user_id", "fingerprint"],
            set_={"name": BlacklistedTrackModel.name},
        ).returning(BlacklistedTrackModel)

        row = (await self.session.execute(upsert_stmt)).scalar_one()

        return row.to_entity()

    async def remove(self, user_id: uuid.UUID, item_ids: list[uuid.UUID]) -> set[uuid.UUID]:
        artist_del = await self.session.execute(
            delete(BlacklistedArtistModel)
            .where(BlacklistedArtistModel.id.in_(item_ids), BlacklistedArtistModel.user_id == user_id)
            .returning(BlacklistedArtistModel.id)
        )
        track_del = await self.session.execute(
            delete(BlacklistedTrackModel)
            .where(BlacklistedTrackModel.id.in_(item_ids), BlacklistedTrackModel.user_id == user_id)
            .returning(BlacklistedTrackModel.id)
        )
        removed: set[uuid.UUID] = set(artist_del.scalars()) | set(track_del.scalars())
        return removed

    async def purge(self, user_id: uuid.UUID) -> int:
        deleted_artists = await self.session.execute(
            delete(BlacklistedArtistModel).where(BlacklistedArtistModel.user_id == user_id)
        )
        deleted_tracks = await self.session.execute(
            delete(BlacklistedTrackModel).where(BlacklistedTrackModel.user_id == user_id)
        )

        total = int(deleted_artists.rowcount) + int(deleted_tracks.rowcount)  # type: ignore[attr-defined]

        return total

    async def get(self, user_id: uuid.UUID) -> UserBlacklist:
        artists_result = await self.session.execute(
            select(BlacklistedArtistModel).where(BlacklistedArtistModel.user_id == user_id)
        )
        tracks_result = await self.session.execute(
            select(BlacklistedTrackModel).where(BlacklistedTrackModel.user_id == user_id)
        )
        return UserBlacklist(
            artists=[row.to_entity() for row in artists_result.scalars().all()],
            tracks=[row.to_entity() for row in tracks_result.scalars().all()],
        )

    async def get_artists(
        self,
        user_id: uuid.UUID,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[BlacklistedArtist]:
        stmt = (
            select(BlacklistedArtistModel)
            .where(BlacklistedArtistModel.user_id == user_id)
            # The ID breaks the ties: pages stay stable between two calls
            .order_by(BlacklistedArtistModel.created_at.desc(), BlacklistedArtistModel.id)
            .limit(limit)
            .offset(offset)
        )

        result = await self.session.execute(stmt)
        return [row.to_entity() for row in result.scalars()]

    async def count_artists(self, user_id: uuid.UUID) -> int:
        stmt = (
            select(func.count()).select_from(BlacklistedArtistModel).where(BlacklistedArtistModel.user_id == user_id)
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def get_tracks(
        self,
        user_id: uuid.UUID,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[BlacklistedTrack]:
        stmt = (
            select(BlacklistedTrackModel)
            .where(BlacklistedTrackModel.user_id == user_id)
            # The ID breaks the ties: pages stay stable between two calls
            .order_by(BlacklistedTrackModel.created_at.desc(), BlacklistedTrackModel.id)
            .limit(limit)
            .offset(offset)
        )

        result = await self.session.execute(stmt)
        return [row.to_entity() for row in result.scalars()]

    async def count_tracks(self, user_id: uuid.UUID) -> int:
        stmt = select(func.count()).select_from(BlacklistedTrackModel).where(BlacklistedTrackModel.user_id == user_id)
        return (await self.session.execute(stmt)).scalar_one()
