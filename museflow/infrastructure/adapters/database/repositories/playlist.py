import uuid
from dataclasses import replace

from sqlalchemy import ColumnElement
from sqlalchemy import Subquery
from sqlalchemy import delete
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy import true
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from museflow.application.ports.repositories.playlist import PlaylistRepository
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.playlist import PlaylistVerdict
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistTrackModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistVerdictModel
from museflow.infrastructure.adapters.database.models.taste import TasteProfileModel
from museflow.infrastructure.adapters.database.models.track import TrackModel
from museflow.infrastructure.adapters.database.models.track import UserTrackModel
from museflow.infrastructure.adapters.database.repositories.track_play import TrackPlaySQLRepository


class PlaylistSQLRepository(PlaylistRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, playlist: Playlist) -> Playlist:
        playlist_db = PlaylistModel.from_entity(playlist)
        self.session.add(playlist_db)

        for i, user_track in enumerate(playlist.tracks):
            self.session.add(PlaylistTrackModel(playlist_id=playlist.id, user_track_id=user_track.id, position=i))

        await self.session.flush()

        return replace(
            playlist_db.to_entity(profile_name=playlist.profile_name, verdict=None, verdict_reason=None),
            tracks=playlist.tracks,
        )

    async def get_list(
        self,
        user_id: uuid.UUID,
        type: PlaylistType | None = None,
        provider: MusicProvider | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Playlist]:
        stmt = (
            select(
                PlaylistModel,
                TasteProfileModel.name.label("profile_name"),
                PlaylistVerdictModel.verdict,
                PlaylistVerdictModel.reason,
            )
            .outerjoin(TasteProfileModel, TasteProfileModel.id == PlaylistModel.profile_id)
            .outerjoin(PlaylistVerdictModel, PlaylistVerdictModel.playlist_id == PlaylistModel.id)
            .where(*self._filters(user_id, type=type, provider=provider))
            # The ID breaks the ties: pages stay stable between two calls
            .order_by(PlaylistModel.created_at.desc(), PlaylistModel.id)
            .limit(limit)
            .offset(offset)
        )

        result = await self.session.execute(stmt)
        return [
            playlist_db.to_entity(profile_name=profile_name, verdict=verdict, verdict_reason=reason)
            for playlist_db, profile_name, verdict, reason in result.tuples()
        ]

    async def count(
        self,
        user_id: uuid.UUID,
        type: PlaylistType | None = None,
        provider: MusicProvider | None = None,
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(PlaylistModel)
            .where(*self._filters(user_id, type=type, provider=provider))
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def get(self, user_id: uuid.UUID, playlist_id: uuid.UUID) -> Playlist | None:
        playlist = aliased(PlaylistModel, name="playlist")
        user_track = aliased(UserTrackModel, name="user_track")
        track = aliased(TrackModel, name="track")
        plays = TrackPlaySQLRepository.plays_summary(user_track)
        stmt = (
            select(
                playlist,
                TasteProfileModel.name.label("profile_name"),
                PlaylistVerdictModel.verdict,
                PlaylistVerdictModel.reason,
                user_track,
                track,
                plays.c.played_count,
                plays.c.played_at_first,
                plays.c.played_at_last,
            )
            .outerjoin(TasteProfileModel, TasteProfileModel.id == playlist.profile_id)
            .outerjoin(PlaylistVerdictModel, PlaylistVerdictModel.playlist_id == playlist.id)
            .outerjoin(PlaylistTrackModel, PlaylistTrackModel.playlist_id == playlist.id)
            .outerjoin(user_track, user_track.id == PlaylistTrackModel.user_track_id)
            .outerjoin(track, track.id == user_track.track_id)
            .join(plays, true())
            .where(playlist.id == playlist_id, playlist.user_id == user_id)
            .order_by(PlaylistTrackModel.position)
        )

        rows = (await self.session.execute(stmt)).all()
        if not rows:
            return None

        playlist_db: PlaylistModel = rows[0].playlist
        tracks = [
            row.user_track.to_entity(
                row.track,
                played_count=row.played_count,
                played_at_first=row.played_at_first,
                played_at_last=row.played_at_last,
            )
            for row in rows
            if row.user_track is not None
        ]
        return replace(
            playlist_db.to_entity(
                profile_name=rows[0].profile_name,
                verdict=rows[0].verdict,
                verdict_reason=rows[0].reason,
            ),
            tracks=tracks,
        )

    async def get_by_job_id(self, user_id: uuid.UUID, job_id: uuid.UUID) -> Playlist | None:
        stmt = select(PlaylistModel.id).where(PlaylistModel.user_id == user_id, PlaylistModel.job_id == job_id)
        playlist_id = (await self.session.execute(stmt)).scalar_one_or_none()
        return await self.get(user_id, playlist_id) if playlist_id is not None else None

    async def get_user_track_ids(self, user_id: uuid.UUID, type: PlaylistType) -> frozenset[uuid.UUID]:
        stmt = (
            select(PlaylistTrackModel.user_track_id)
            .join(PlaylistModel, PlaylistModel.id == PlaylistTrackModel.playlist_id)
            .where(PlaylistModel.user_id == user_id, PlaylistModel.type == type)
            .distinct()
        )
        result = await self.session.execute(stmt)
        return frozenset(result.scalars().all())

    async def delete(self, user_id: uuid.UUID, playlist_id: uuid.UUID) -> bool:
        filters = [PlaylistModel.id == playlist_id, PlaylistModel.user_id == user_id]
        await self._freeze_verdicts(filters)

        stmt = delete(PlaylistModel).where(*filters).returning(PlaylistModel.id)
        result = await self.session.execute(stmt)
        deleted = result.scalar_one_or_none() is not None
        return deleted

    async def purge(
        self,
        user_id: uuid.UUID,
        type: PlaylistType | None = None,
        provider: MusicProvider | None = None,
    ) -> int:
        filters = self._filters(user_id, type=type, provider=provider)
        await self._freeze_verdicts(filters)

        stmt = delete(PlaylistModel).where(*filters).returning(PlaylistModel.id)
        result = await self.session.execute(stmt)
        deleted_ids = result.scalars().all()
        return len(deleted_ids)

    async def upsert_verdict(self, verdict: PlaylistVerdict) -> None:
        row = PlaylistVerdictModel.from_entity(verdict)
        columns = PlaylistVerdictModel.__table__.columns

        stmt = pg_insert(PlaylistVerdictModel).values({column.key: getattr(row, column.key) for column in columns})
        stmt = stmt.on_conflict_do_update(
            index_elements=["playlist_id"],
            set_={"verdict": stmt.excluded.verdict, "reason": stmt.excluded.reason, "updated_at": func.now()},
        )
        await self.session.execute(stmt)

    async def delete_verdict(self, user_id: uuid.UUID, playlist_id: uuid.UUID) -> None:
        stmt = delete(PlaylistVerdictModel).where(
            PlaylistVerdictModel.user_id == user_id, PlaylistVerdictModel.playlist_id == playlist_id
        )
        await self.session.execute(stmt)

    async def _freeze_verdicts(self, filters: list[ColumnElement[bool]]) -> None:
        """Saves the ratings of the playlists' tracks on their verdicts, before the playlists go with their tracks."""
        ratings = self._ratings(filters)
        stmt = (
            update(PlaylistVerdictModel)
            .where(PlaylistVerdictModel.playlist_id == ratings.c.playlist_id)
            .values(
                tracks_count=ratings.c.tracks_count,
                rated_count=ratings.c.rated_count,
                rated_sum=ratings.c.rated_sum,
            )
        )
        await self.session.execute(stmt)

    @staticmethod
    def _ratings(filters: list[ColumnElement[bool]]) -> Subquery:
        """The ratings of the tracks of each playlist matching the filters; no row for one without tracks."""
        return (
            select(
                PlaylistTrackModel.playlist_id,
                func.count().label("tracks_count"),
                func.count(UserTrackModel.score).label("rated_count"),
                func.coalesce(func.sum(UserTrackModel.score), 0).label("rated_sum"),
            )
            .join(PlaylistModel, PlaylistModel.id == PlaylistTrackModel.playlist_id)
            .join(UserTrackModel, UserTrackModel.id == PlaylistTrackModel.user_track_id)
            .where(*filters)
            .group_by(PlaylistTrackModel.playlist_id)
            .subquery("ratings")
        )

    @staticmethod
    def _filters(
        user_id: uuid.UUID,
        type: PlaylistType | None,
        provider: MusicProvider | None,
    ) -> list[ColumnElement[bool]]:
        filters = [PlaylistModel.user_id == user_id]

        if type is not None:
            filters.append(PlaylistModel.type == type)
        if provider is not None:
            filters.append(PlaylistModel.provider == provider)

        return filters
