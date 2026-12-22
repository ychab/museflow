import uuid
from dataclasses import replace
from typing import Any

from sqlalchemy import CTE
from sqlalchemy import ColumnElement
from sqlalchemy import Row
from sqlalchemy import Select
from sqlalchemy import Subquery
from sqlalchemy import and_
from sqlalchemy import delete
from sqlalchemy import func
from sqlalchemy import or_
from sqlalchemy import select
from sqlalchemy import true
from sqlalchemy import union_all
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.selectable import LateralFromClause

from museflow.application.outputs.playlist import PlaylistQualityGroup
from museflow.application.outputs.playlist import PlaylistQualitySummary
from museflow.application.outputs.playlist import PlaylistQualityTotals
from museflow.application.ports.repositories.playlist import PlaylistRepository
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.playlist import PlaylistVerdict
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistQualityGroupBy
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import Verdict
from museflow.infrastructure.adapters.database.models.llm import LLMUsageModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistTrackModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistVerdictModel
from museflow.infrastructure.adapters.database.models.taste import TasteProfileModel
from museflow.infrastructure.adapters.database.models.track import ProviderLinkDict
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
            playlist_db.to_entity(
                profile_name=playlist.profile_name,
                verdict=None,
                verdict_reason=None,
                cover_provider_id=self._cover_provider_id(playlist.tracks, playlist.provider),
            ),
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
        first_track = self._first_track_links()
        stmt = (
            select(
                PlaylistModel,
                TasteProfileModel.name.label("profile_name"),
                PlaylistVerdictModel.verdict,
                PlaylistVerdictModel.reason,
                first_track.c.provider_links,
            )
            .outerjoin(TasteProfileModel, TasteProfileModel.id == PlaylistModel.profile_id)
            .outerjoin(PlaylistVerdictModel, PlaylistVerdictModel.playlist_id == PlaylistModel.id)
            .outerjoin(first_track, true())
            .where(*self._filters(user_id, type=type, provider=provider))
            # The ID breaks the ties: pages stay stable between two calls
            .order_by(PlaylistModel.created_at.desc(), PlaylistModel.id)
            .limit(limit)
            .offset(offset)
        )

        result = await self.session.execute(stmt)
        return [
            playlist_db.to_entity(
                profile_name=profile_name,
                verdict=verdict,
                verdict_reason=reason,
                cover_provider_id=self._linked_provider_id(links, playlist_db.provider),
            )
            for playlist_db, profile_name, verdict, reason, links in result.tuples()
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
                cover_provider_id=self._cover_provider_id(tracks, playlist_db.provider),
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

    async def get_quality(
        self,
        user_id: uuid.UUID | None,
        group_by: list[PlaylistQualityGroupBy],
    ) -> PlaylistQualitySummary:
        judged = self._judged_playlists(user_id)

        # One row per playlist and model, whatever the steps and attempts: a deleted playlist lost its link to the
        # usage, its verdict kept the run
        models = (
            select(judged.c.id, LLMUsageModel.model)
            .join(
                LLMUsageModel,
                and_(
                    LLMUsageModel.user_id == judged.c.user_id,
                    or_(
                        LLMUsageModel.playlist_id == judged.c.playlist_id,
                        LLMUsageModel.run_id == judged.c.run_id,
                    ),
                ),
            )
            .distinct()
            .subquery("models")
        )

        columns: dict[PlaylistQualityGroupBy, ColumnElement[Any]] = {
            PlaylistQualityGroupBy.MODEL: models.c.model,
            PlaylistQualityGroupBy.FOCUS: judged.c.focus,
            PlaylistQualityGroupBy.TYPE: judged.c.type,
        }
        keys = [columns[grouping] for grouping in group_by]

        sums = [
            func.count().label("playlists"),
            func.count(judged.c.verdict).label("verdicts"),
            func.count().filter(judged.c.verdict == Verdict.UP).label("verdicts_up"),
            func.coalesce(func.sum(judged.c.tracks_count), 0).label("tracks_count"),
            func.coalesce(func.sum(judged.c.rated_count), 0).label("rated_count"),
            func.coalesce(func.sum(judged.c.rated_sum), 0).label("rated_sum"),
        ]
        groups_stmt: Select[*tuple[Any, ...]] = select(*keys, *sums).select_from(judged)
        # Only then: a playlist of two models would count twice in the other groupings
        if PlaylistQualityGroupBy.MODEL in group_by:
            groups_stmt = groups_stmt.outerjoin(models, models.c.id == judged.c.id)

        groups = (await self.session.execute(groups_stmt.group_by(*keys).order_by(*keys))).all()
        total = (await self.session.execute(select(*sums).select_from(judged))).one()

        return PlaylistQualitySummary(
            groups=[
                PlaylistQualityGroup(
                    values=[None if value is None else str(value) for value in row[: len(keys)]],
                    totals=self._quality_totals(row),
                )
                for row in groups
            ],
            total=self._quality_totals(total),
        )

    async def _freeze_verdicts(self, filters: list[ColumnElement[bool]]) -> None:
        """Saves the ratings of the playlists' tracks on their verdicts, before the playlists go with their tracks."""
        # Locked until they are deleted: a verdict given meanwhile would miss its ratings for good
        await self.session.execute(select(PlaylistModel.id).where(*filters).with_for_update())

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
    def _first_track_links() -> LateralFromClause:
        """The `provider_links` of the first track of each playlist the outer query selects, by position.

        A LATERAL subquery, run once per playlist row: join it with `.outerjoin(..., true())`, as a playlist without
        tracks keeps its row, with no links.
        """
        # The first row is picked before the joins: they would else read every track of the playlist
        first_user_track_id = (
            select(PlaylistTrackModel.user_track_id)
            .where(PlaylistTrackModel.playlist_id == PlaylistModel.id)
            .order_by(PlaylistTrackModel.position)
            .limit(1)
            .correlate(PlaylistModel)
            .scalar_subquery()
        )
        return (
            select(TrackModel.provider_links)
            .join(UserTrackModel, UserTrackModel.track_id == TrackModel.id)
            .where(UserTrackModel.id == first_user_track_id)
            .lateral("first_track")
        )

    @staticmethod
    def _cover_provider_id(tracks: list[UserTrack], provider: MusicProvider) -> str | None:
        """The provider's ID of the first of these tracks, given in the playlist's order.

        None without tracks, or when that one has no link there.
        """
        return tracks[0].track.get_provider_id(provider) if tracks else None

    @staticmethod
    def _linked_provider_id(links: list[ProviderLinkDict] | None, provider: MusicProvider) -> str | None:
        """The provider's ID in the stored links of a track; None without a track or a link there."""
        return next((link["provider_id"] for link in links or [] if link["provider"] == provider), None)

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

    def _judged_playlists(self, user_id: uuid.UUID | None) -> CTE:
        """The generated playlists, with or without a verdict, then the verdicts whose playlist is deleted."""
        playlist_filters: list[ColumnElement[bool]] = [PlaylistModel.type != PlaylistType.HISTORY]
        verdict_filters: list[ColumnElement[bool]] = [PlaylistVerdictModel.playlist_id.is_(None)]

        if user_id is not None:
            playlist_filters.append(PlaylistModel.user_id == user_id)
            verdict_filters.append(PlaylistVerdictModel.user_id == user_id)

        ratings = self._ratings(playlist_filters)
        kept = (
            select(
                PlaylistModel.id,
                PlaylistModel.user_id,
                PlaylistModel.id.label("playlist_id"),
                PlaylistVerdictModel.run_id,
                PlaylistModel.type,
                PlaylistModel.focus,
                PlaylistVerdictModel.verdict,
                ratings.c.tracks_count,
                ratings.c.rated_count,
                ratings.c.rated_sum,
            )
            .outerjoin(PlaylistVerdictModel, PlaylistVerdictModel.playlist_id == PlaylistModel.id)
            .outerjoin(ratings, ratings.c.playlist_id == PlaylistModel.id)
            .where(*playlist_filters)
        )

        deleted = select(
            PlaylistVerdictModel.id,
            PlaylistVerdictModel.user_id,
            PlaylistVerdictModel.playlist_id,
            PlaylistVerdictModel.run_id,
            PlaylistVerdictModel.type,
            PlaylistVerdictModel.focus,
            PlaylistVerdictModel.verdict,
            PlaylistVerdictModel.tracks_count,
            PlaylistVerdictModel.rated_count,
            PlaylistVerdictModel.rated_sum,
        ).where(*verdict_filters)

        return union_all(kept, deleted).cte("judged")

    @staticmethod
    def _quality_totals(row: Row[*tuple[Any, ...]]) -> PlaylistQualityTotals:
        return PlaylistQualityTotals(
            playlists=row.playlists,
            verdicts=row.verdicts,
            verdicts_up=row.verdicts_up,
            tracks_count=row.tracks_count,
            rated_count=row.rated_count,
            rated_sum=row.rated_sum,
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
