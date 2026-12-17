import uuid

from sqlalchemy import DateTime
from sqlalchemy import Uuid
from sqlalchemy import bindparam
from sqlalchemy import distinct
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy import true
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.orm.util import AliasedClass
from sqlalchemy.sql.selectable import LateralFromClause

from museflow.application.ports.repositories.track_play import TrackPlayRepository
from museflow.domain.value_objects.taste import ListeningPeriod
from museflow.domain.value_objects.taste import PeriodTrack
from museflow.domain.value_objects.track import TrackPlay
from museflow.infrastructure.adapters.database.models.track import TrackModel
from museflow.infrastructure.adapters.database.models.track import TrackPlayModel
from museflow.infrastructure.adapters.database.models.track import UserTrackModel


class TrackPlaySQLRepository(TrackPlayRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def plays_summary(user_track: type[UserTrackModel] | AliasedClass[UserTrackModel]) -> LateralFromClause:
        """The play data of each track a query loads: `played_count`, `played_at_first` and `played_at_last`.

        Shared with the repositories that load tracks (tracks, playlists): they need the dates of the plays, which no
        column keeps, and the count comes with them; each of their queries joins this subquery with
        `.join(plays, true())` and passes its three columns to `UserTrackModel.to_entity`, which requires them.

        PostgreSQL runs this LATERAL subquery once per row of the outer query, with that row's `user_track.id` in
        scope: one pass over the track's plays in the `(user_track_id, played_at)` index gives the three values,
        without reading the table (index-only scan). Unlike a join on plays grouped by track, it only computes the
        tracks the query loads, whatever the number of plays of the other users. An aggregate without GROUP BY always
        returns one row, so a track without plays keeps its row, with a count of 0 and no dates.

        Args:
            user_track: The user's track the outer query selects, `UserTrackModel` or its alias: the subquery
                correlates to it. Any other one would join every row to every track's plays.
        """
        return (
            select(
                # count(*), not count(id): the id is not in the index, which would send every count to the table
                func.count().label("played_count"),
                func.min(TrackPlayModel.played_at).label("played_at_first"),
                func.max(TrackPlayModel.played_at).label("played_at_last"),
            )
            .where(TrackPlayModel.user_track_id == user_track.id)
            .lateral("plays")
        )

    async def bulk_create(self, plays: list[TrackPlay]) -> int:
        rows = [TrackPlayModel.from_entity(play) for play in plays]

        # Two arrays, not one parameter per value: the SQL text is the same whatever the number of plays. PostgreSQL
        # keeps each text of a connection prepared, and those of an import would take hundreds of MiB.
        new_plays = (
            func.unnest(
                bindparam("user_track_ids", [row.user_track_id for row in rows], type_=ARRAY(Uuid)),
                bindparam("played_at", [row.played_at for row in rows], type_=ARRAY(DateTime(timezone=True))),
            )
            .table_valued("user_track_id", "played_at")
            .render_derived()
        )

        # One statement: each track's count grows by the plays it really got, those skipped as already saved left
        # out, and an import running alongside adds to the count rather than writing over it.
        inserted = (
            pg_insert(TrackPlayModel)
            .from_select(["user_track_id", "played_at"], select(new_plays.c.user_track_id, new_plays.c.played_at))
            .on_conflict_do_nothing(index_elements=["user_track_id", "played_at"])
            .returning(TrackPlayModel.user_track_id)
            .cte("inserted")
        )
        added = (
            select(inserted.c.user_track_id, func.count().label("plays"))
            .group_by(inserted.c.user_track_id)
            .cte("added")
        )
        stmt = (
            update(UserTrackModel)
            .where(UserTrackModel.id == added.c.user_track_id)
            .values(played_count=UserTrackModel.played_count + added.c.plays)
            .returning(added.c.plays)
            .execution_options(synchronize_session=False)
        )

        return sum((await self.session.execute(stmt)).scalars())

    async def count_played_tracks(self, user_id: uuid.UUID, min_score: int | None = None) -> int:
        stmt = (
            select(func.count(distinct(TrackPlayModel.user_track_id)))
            .join(UserTrackModel, UserTrackModel.id == TrackPlayModel.user_track_id)
            .where(UserTrackModel.user_id == user_id)
        )
        if min_score is not None:
            stmt = stmt.where(UserTrackModel.score >= min_score)

        return (await self.session.execute(stmt)).scalar_one()

    async def get_periods(
        self,
        user_id: uuid.UUID,
        periods: int,
        tracks_per_period: int,
        min_score: int | None = None,
    ) -> list[ListeningPeriod]:
        # 1. The user's plays, each numbered with its period: ntile() deals them out, oldest first, into `periods`
        #    groups of the same size.
        user_plays = (
            select(
                TrackPlayModel.user_track_id,
                TrackPlayModel.played_at,
                func.ntile(periods).over(order_by=TrackPlayModel.played_at).label("period"),
            )
            .join(UserTrackModel, UserTrackModel.id == TrackPlayModel.user_track_id)
            .where(UserTrackModel.user_id == user_id)
        )
        if min_score is not None:
            user_plays = user_plays.where(UserTrackModel.score >= min_score)

        plays = user_plays.cte("plays")

        # 2. Each period's first and last play and its number of plays.
        bounds = (
            select(
                plays.c.period,
                func.min(plays.c.played_at).label("start"),
                func.max(plays.c.played_at).label("end"),
                func.count().label("plays"),
            )
            .group_by(plays.c.period)
            .cte("bounds")
        )

        # 3. The plays of each track in each period, ranked within the period: most played first.
        track_plays = (
            select(plays.c.period, plays.c.user_track_id, func.count().label("plays"))
            .group_by(plays.c.period, plays.c.user_track_id)
            .cte("track_plays")
        )
        ranked = select(
            track_plays,
            func.row_number()
            .over(
                partition_by=track_plays.c.period,
                order_by=(track_plays.c.plays.desc(), track_plays.c.user_track_id),
            )
            .label("rank"),
        ).cte("ranked")

        # 4. The top tracks of each period, with their period, and their play data over the whole history.
        user_track = aliased(UserTrackModel, name="user_track")
        track = aliased(TrackModel, name="track")
        summary = self.plays_summary(user_track)
        stmt = (
            select(
                ranked.c.period,
                ranked.c.plays,
                bounds.c.start,
                bounds.c.end,
                bounds.c.plays.label("period_plays"),
                user_track,
                track,
                summary.c.played_count,
                summary.c.played_at_first,
                summary.c.played_at_last,
            )
            .join(bounds, bounds.c.period == ranked.c.period)
            .join(user_track, user_track.id == ranked.c.user_track_id)
            .join(track, track.id == user_track.track_id)
            .join(summary, true())
            .where(ranked.c.rank <= tracks_per_period)
            .order_by(ranked.c.period, ranked.c.rank)
        )

        listening_periods: dict[int, ListeningPeriod] = {}

        for row in (await self.session.execute(stmt)).all():
            listening_period = listening_periods.setdefault(
                row.period,
                ListeningPeriod(start=row.start, end=row.end, plays=row.period_plays, tracks=[]),
            )
            user_track_entity = row.user_track.to_entity(
                row.track,
                played_count=row.played_count,
                played_at_first=row.played_at_first,
                played_at_last=row.played_at_last,
            )
            listening_period.tracks.append(PeriodTrack(user_track=user_track_entity, plays=row.plays))

        return list(listening_periods.values())
