import dataclasses
import itertools
import uuid
from collections.abc import Sequence
from datetime import date
from datetime import datetime
from typing import Any
from typing import Final

from sqlalchemy import BigInteger
from sqlalchemy import Boolean
from sqlalchemy import ColumnElement
from sqlalchemy import Integer
from sqlalchemy import Row
from sqlalchemy import Select
from sqlalchemy import String
from sqlalchemy import TextClause
from sqlalchemy import Uuid
from sqlalchemy import and_
from sqlalchemy import any_
from sqlalchemy import bindparam
from sqlalchemy import delete
from sqlalchemy import func
from sqlalchemy import literal_column
from sqlalchemy import or_
from sqlalchemy import select
from sqlalchemy import text
from sqlalchemy import true
from sqlalchemy import tuple_
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import Label
from sqlalchemy.sql.selectable import LateralFromClause

from museflow.application.outputs.pagination import TrackPageKey
from museflow.application.outputs.stats import ArtistStats
from museflow.application.outputs.stats import LibraryStats
from museflow.application.outputs.stats import TagStats
from museflow.application.ports.repositories.track import TrackRepository
from museflow.domain.const import TRACK_PROVIDER_LINKS_MAX
from museflow.domain.entities.track import Track
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTag
from museflow.domain.enums import GenreTier
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import SortOrder
from museflow.domain.enums import TrackOrderBy
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import TrackNotFoundError
from museflow.domain.types import LocaleCode
from museflow.domain.types import TrackOrdering
from museflow.domain.value_objects.track import TrackKnownIdentifiers
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.adapters.database.models import UserTrackModel
from museflow.infrastructure.adapters.database.repositories.track_play import TrackPlaySQLRepository


class TrackSQLRepository(TrackRepository):
    _ENRICH_FIELD_TO_COLUMN: Final[dict[EnrichField, str]] = {
        EnrichField.GENRE: "genres",
        EnrichField.MOOD: "moods",
        EnrichField.LOCALE: "locales",
    }
    # The links already held, then the incoming ones they don't hold yet: a re-import adds no duplicate, and the
    # first link of a provider, the one a track plays from, stays first. Bounded, as any user's import adds to a row
    # every listener loads.
    _MERGE_PROVIDER_LINKS: Final[TextClause] = text(
        "museflow_track.provider_links || (SELECT COALESCE(jsonb_agg(elem), '[]'::jsonb) FROM ("
        "SELECT elem FROM jsonb_array_elements(excluded.provider_links) AS elem "
        "WHERE NOT museflow_track.provider_links @> jsonb_build_array(elem) "
        "LIMIT GREATEST(0, :links_max - jsonb_array_length(museflow_track.provider_links))) AS added)"
    ).bindparams(bindparam("links_max", TRACK_PROVIDER_LINKS_MAX, type_=Integer))

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_list(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider | None = None,
        min_score: int | None = None,
        max_score: int | None = None,
        source: TrackSource | None = None,
        unrated_only: bool = False,
        exclude_rating_skipped: bool = False,
        rating_skipped_only: bool = False,
        artist_name: str | None = None,
        played_first_min: date | None = None,
        played_first_max: date | None = None,
        played_last_min: date | None = None,
        played_last_max: date | None = None,
        exclude_ids: list[uuid.UUID] | None = None,
        titles: list[str] | None = None,
        genres: list[GenreTag] | None = None,
        moods: list[MoodTag] | None = None,
        locales: list[LocaleCode] | None = None,
        order: TrackOrdering | None = None,
        offset: int | None = None,
        limit: int | None = None,
    ) -> list[UserTrack]:
        plays = TrackPlaySQLRepository.plays_summary(UserTrackModel)
        stmt = (
            select(UserTrackModel, TrackModel, plays.c.played_count, plays.c.played_at_first, plays.c.played_at_last)
            .join(TrackModel, TrackModel.id == UserTrackModel.track_id)
            .join(plays, true())
            .where(UserTrackModel.user_id == user_id)
        )

        # Basic filters
        if exclude_ids:
            stmt = stmt.where(UserTrackModel.id.notin_(exclude_ids))
        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))
        if provider is not None:
            stmt = stmt.where(self._filter_by_provider(provider))

        # Name filters
        if titles is not None:
            stmt = stmt.where(func.split_part(TrackModel.fingerprint, "|", 1).in_(titles))
        if artist_name is not None:
            stmt = stmt.where(self._filter_by_primary_artist(artist_name))

        # Score filters
        if min_score is not None:
            stmt = stmt.where(UserTrackModel.score >= min_score)
        if max_score is not None:
            stmt = stmt.where(UserTrackModel.score <= max_score)

        # Rating filters
        if unrated_only:
            stmt = stmt.where(UserTrackModel.score.is_(None))
        if exclude_rating_skipped:
            stmt = stmt.where(UserTrackModel.rating_skipped.is_(False))
        if rating_skipped_only:
            stmt = stmt.where(UserTrackModel.rating_skipped.is_(True))

        # Play filters
        if played_first_min is not None:
            stmt = stmt.where(func.date(plays.c.played_at_first) >= played_first_min)
        if played_first_max is not None:
            stmt = stmt.where(func.date(plays.c.played_at_first) <= played_first_max)
        if played_last_min is not None:
            stmt = stmt.where(func.date(plays.c.played_at_last) >= played_last_min)
        if played_last_max is not None:
            stmt = stmt.where(func.date(plays.c.played_at_last) <= played_last_max)

        # Tag filters
        if genres is not None:
            stmt = stmt.where(TrackModel.genres.overlap([g.value for g in genres]))
        if moods is not None:
            stmt = stmt.where(TrackModel.moods.overlap([m.value for m in moods]))
        if locales is not None:
            stmt = stmt.where(TrackModel.locales.overlap(locales))

        # Ordering
        if order is None and min_score is not None:
            stmt = stmt.order_by(UserTrackModel.score.desc().nulls_last())
        else:
            for order_by, sort_order in order or [(TrackOrderBy.CREATED_AT, SortOrder.ASC)]:
                if order_by == TrackOrderBy.RANDOM:
                    stmt = stmt.order_by(func.random())
                    break  # RANDOM cannot be combined with further columns

                # The play data comes from the plays, the primary artist from the track, the others (the dates, the
                # score) from the user's track: the last created is the last new to them, not to the catalog
                column: ColumnElement[Any]
                if order_by.value in plays.c:
                    column = plays.c[order_by.value]
                elif order_by == TrackOrderBy.ARTIST:
                    column = TrackModel.artists[0].as_string()
                else:
                    column = getattr(UserTrackModel, order_by.value)
                if order_by.nullable:
                    stmt = stmt.order_by(
                        column.asc().nulls_last() if sort_order == SortOrder.ASC else column.desc().nulls_last()
                    )
                elif sort_order == SortOrder.DESC:
                    stmt = stmt.order_by(column.desc())
                else:
                    stmt = stmt.order_by(column.asc())

        # Pagination
        if offset is not None:
            stmt = stmt.offset(offset)
        if limit is not None:
            stmt = stmt.limit(limit)

        rows = (await self.session.execute(stmt)).all()
        return [
            user_track_db.to_entity(track_db, played_count=played_count, played_at_first=first, played_at_last=last)
            for user_track_db, track_db, played_count, first, last in rows
        ]

    async def get_catalog(
        self,
        fingerprints: list[str] | None = None,
        missing_fields: frozenset[EnrichField] | None = None,
        limit: int | None = None,
    ) -> list[Track]:
        stmt = (
            select(TrackModel)
            .where(*self._catalog_conditions(fingerprints, missing_fields))
            .order_by(TrackModel.created_at, TrackModel.id)
            .limit(limit)
        )

        return [track_db.to_entity() for track_db in (await self.session.execute(stmt)).scalars()]

    async def count(
        self,
        user_id: uuid.UUID,
        source: TrackSource | None = None,
        unrated_only: bool = False,
        exclude_rating_skipped: bool = False,
        artist_name: str | None = None,
    ) -> int:
        stmt = select(func.count()).select_from(UserTrackModel).where(UserTrackModel.user_id == user_id)

        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))
        if unrated_only:
            stmt = stmt.where(UserTrackModel.score.is_(None))
        if exclude_rating_skipped:
            stmt = stmt.where(UserTrackModel.rating_skipped.is_(False))
        if artist_name is not None:
            stmt = stmt.join(TrackModel, TrackModel.id == UserTrackModel.track_id).where(
                self._filter_by_primary_artist(artist_name)
            )

        return (await self.session.execute(stmt)).scalar_one()

    async def search(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider | None = None,
        artist: str | None = None,
        name: str | None = None,
        source: TrackSource | None = None,
        user_track_id: uuid.UUID | None = None,
        after: TrackPageKey | None = None,
        limit: int | None = None,
    ) -> list[UserTrack]:
        # No index serves this sort, its columns being in two tables: a page sorts all of the user's tracks, about
        # 15 ms for 10,000 of them. A copy of the name on the user's track would bring the index back.
        order = (TrackModel.name, UserTrackModel.id)
        page = (
            select(UserTrackModel.id)
            .join(TrackModel, TrackModel.id == UserTrackModel.track_id)
            .where(UserTrackModel.user_id == user_id)
            .order_by(*order)
        )

        if provider is not None:
            page = page.where(self._filter_by_provider(provider))
        # Escaped: a `%` or a `_` the user types is a character to find, not a wildcard
        if artist is not None:
            page = page.where(TrackModel.artists[0].as_string().icontains(artist, autoescape=True))
        if name is not None:
            page = page.where(TrackModel.name.icontains(name, autoescape=True))
        if source is not None:
            page = page.where(self._filter_by_source(source))
        if user_track_id is not None:
            page = page.where(UserTrackModel.id == user_track_id)
        if after is not None:
            page = page.where(tuple_(TrackModel.name, UserTrackModel.id) > tuple_(after.name, after.id))
        if limit is not None:
            page = page.limit(limit)

        # The page first, then its plays: joined at once, PostgreSQL may count those of the whole library
        plays = TrackPlaySQLRepository.plays_summary(UserTrackModel)
        stmt = (
            select(UserTrackModel, TrackModel, plays.c.played_count, plays.c.played_at_first, plays.c.played_at_last)
            .join(TrackModel, TrackModel.id == UserTrackModel.track_id)
            .join(plays, true())
            .where(UserTrackModel.id.in_(page))
            .order_by(*order)
        )

        rows = (await self.session.execute(stmt)).all()
        return [
            user_track_db.to_entity(track_db, played_count=played_count, played_at_first=first, played_at_last=last)
            for user_track_db, track_db, played_count, first, last in rows
        ]

    async def get_known_identifiers(
        self,
        user_id: uuid.UUID,
        fingerprints: list[str],
    ) -> TrackKnownIdentifiers:
        stmt = (
            select(TrackModel.fingerprint)
            .join(UserTrackModel, UserTrackModel.track_id == TrackModel.id)
            .where(UserTrackModel.user_id == user_id, TrackModel.fingerprint.in_(fingerprints))
        )

        result = await self.session.execute(stmt)
        known_fingerprints = frozenset(row.fingerprint for row in result.fetchall())

        return TrackKnownIdentifiers(fingerprints=known_fingerprints)

    async def get_covered_artists(self, user_id: uuid.UUID, limit: int) -> dict[str, int]:
        artist = TrackModel.artists[0].as_string()
        tracks_count = func.count()
        stmt = (
            select(artist, tracks_count)
            .select_from(UserTrackModel)
            .join(TrackModel, TrackModel.id == UserTrackModel.track_id)
            .where(UserTrackModel.user_id == user_id)
            .group_by(artist)
            .order_by(tracks_count.desc(), artist.asc())
            .limit(limit)
        )
        rows = (await self.session.execute(stmt)).all()
        return {name: count for name, count in rows}

    async def get_artist_stats(
        self,
        user_id: uuid.UUID,
        source: TrackSource | None = None,
        score_min: int | None = None,
        score_max: int | None = None,
    ) -> list[ArtistStats]:
        plays = TrackPlaySQLRepository.plays_summary(UserTrackModel)
        artist = TrackModel.artists[0].as_string()

        stmt = (
            select(artist.label("artist"), *self._stats_columns(plays, score_min, score_max))
            .select_from(UserTrackModel)
            .join(TrackModel, TrackModel.id == UserTrackModel.track_id)
            .join(plays, true())
            .where(UserTrackModel.user_id == user_id)
            .group_by(artist)
        )
        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))

        rows = (await self.session.execute(stmt)).all()
        return [
            ArtistStats(
                artist=row.artist,
                track_count=row.track_count,
                plays_count=row.plays_count,
                rated_count=row.rated_count,
                rated_sum=row.rated_sum,
            )
            for row in rows
        ]

    async def get_tag_stats(
        self,
        user_id: uuid.UUID,
        field: EnrichField,
        tier: GenreTier | None = None,
        source: TrackSource | None = None,
        score_min: int | None = None,
        score_max: int | None = None,
    ) -> list[TagStats]:
        if tier is not None and field != EnrichField.GENRE:
            raise ValueError(f"A genre tier only applies to genres, not to {field}")

        plays = TrackPlaySQLRepository.plays_summary(UserTrackModel)
        column = getattr(TrackModel, self._ENRICH_FIELD_TO_COLUMN[field])

        if tier is not None:
            # PostgreSQL arrays start at 1; past the end, the element is NULL
            tag = column[tier.position + 1]
            tags = select(tag.label("tag")).where(tag.is_not(None)).correlate(TrackModel).lateral("tags")
        else:
            # DISTINCT: a tag listed twice on a track counts the track once
            tags = select(func.unnest(column).label("tag")).distinct().correlate(TrackModel).lateral("tags")

        stmt = (
            select(tags.c.tag, *self._stats_columns(plays, score_min, score_max))
            .select_from(UserTrackModel)
            .join(TrackModel, TrackModel.id == UserTrackModel.track_id)
            .join(tags, true())
            .join(plays, true())
            .where(UserTrackModel.user_id == user_id)
            .group_by(tags.c.tag)
        )
        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))

        rows = (await self.session.execute(stmt)).all()
        return [
            TagStats(
                tag=row.tag,
                track_count=row.track_count,
                plays_count=row.plays_count,
                rated_count=row.rated_count,
                rated_sum=row.rated_sum,
            )
            for row in rows
        ]

    async def get_library_stats(
        self,
        user_id: uuid.UUID,
        field: EnrichField,
        source: TrackSource | None = None,
        score_min: int | None = None,
        score_max: int | None = None,
    ) -> LibraryStats:
        rated = self._rated_condition(score_min, score_max)
        stmt = (
            select(
                func.count().label("track_count"),
                func.count().filter(rated).label("rated_count"),
                func.coalesce(func.sum(UserTrackModel.score).filter(rated), 0).cast(BigInteger).label("rated_sum"),
                func.count().filter(self._missing_condition(field)).label("unenriched_count"),
            )
            .select_from(UserTrackModel)
            .join(TrackModel, TrackModel.id == UserTrackModel.track_id)
            .where(UserTrackModel.user_id == user_id)
        )
        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))

        row = (await self.session.execute(stmt)).one()
        return LibraryStats(
            track_count=row.track_count,
            rated_count=row.rated_count,
            rated_sum=row.rated_sum,
            unenriched_count=row.unenriched_count,
        )

    async def rank_for_enrichment(
        self,
        missing_fields: frozenset[EnrichField] | None = None,
        fingerprints: list[str] | None = None,
        listener_id: uuid.UUID | None = None,
        max_tracks_per_listener: int | None = None,
        limit: int | None = None,
    ) -> list[uuid.UUID]:
        # Run once per listener: their most played tracks, read in the order of the index on the play count, stop
        # at the limit, so that a listener costs their limit, not their library
        most_played = (UserTrackModel.played_count.desc(), UserTrackModel.track_id)
        listener_ranks = (
            select(UserTrackModel.track_id, func.row_number().over(order_by=most_played).label("rank"))
            .where(UserTrackModel.user_id == UserModel.id)
            .order_by(*most_played)
            .limit(max_tracks_per_listener)
            .lateral("listener_ranks")
        )

        scores_stmt = (
            select(listener_ranks.c.track_id, func.sum(1.0 / listener_ranks.c.rank).label("score"))
            .select_from(UserModel)
            .join(listener_ranks, true())
            .group_by(listener_ranks.c.track_id)
        )
        if listener_id is not None:
            scores_stmt = scores_stmt.where(UserModel.id == listener_id)

        scores_sq = scores_stmt.subquery()

        stmt = (
            select(TrackModel.id)
            .outerjoin(scores_sq, scores_sq.c.track_id == TrackModel.id)
            .where(self._unclaimed_condition(), *self._catalog_conditions(fingerprints, missing_fields))
            .order_by(func.coalesce(scores_sq.c.score, 0).desc(), TrackModel.created_at, TrackModel.id)
            .limit(limit)
        )
        if listener_id is not None or max_tracks_per_listener is not None:
            stmt = stmt.where(scores_sq.c.score.is_not(None))

        return list((await self.session.execute(stmt)).scalars())

    async def claim_for_enrichment(
        self,
        track_ids: list[uuid.UUID],
        until: datetime,
        missing_fields: frozenset[EnrichField] | None = None,
    ) -> list[Track]:
        # A track another run holds is skipped, not waited for: it is that run's to pay. Checked again under the lock,
        # with the fields: another run may have enriched and freed it since the ranking.
        locked = (
            self._locked_by_fingerprint(track_ids, skip_locked=True)
            .where(self._unclaimed_condition(), *self._catalog_conditions(None, missing_fields))
            .cte()
        )

        stmt = (
            update(TrackModel)
            .where(TrackModel.id == locked.c.id)
            .values(enrich_retry_at=until)
            .returning(TrackModel)
            .execution_options(synchronize_session=False)
        )

        return [track_db.to_entity() for track_db in (await self.session.execute(stmt)).scalars()]

    async def release_for_enrichment(self, track_ids: list[uuid.UUID], until: datetime) -> None:
        locked = self._locked_by_fingerprint(track_ids, skip_locked=False).cte()

        await self.session.execute(
            update(TrackModel)
            .where(TrackModel.id == locked.c.id, TrackModel.enrich_retry_at == until)
            .values(enrich_retry_at=None)
            .execution_options(synchronize_session=False)
        )

    async def bulk_upsert_catalog(self, tracks: list[Track], batch_size: int) -> dict[str, uuid.UUID]:
        track_ids: dict[str, uuid.UUID] = {}

        # In fingerprint order, across the batches too: see _by_fingerprint
        for chunk in itertools.batched(sorted(tracks, key=self._by_fingerprint), batch_size, strict=False):
            track_ids |= await self._upsert_tracks(list(chunk))

        return track_ids

    async def bulk_upsert(self, user_tracks: list[UserTrack], batch_size: int) -> tuple[dict[str, UserTrack], int]:
        tracks_saved: dict[str, UserTrack] = {}
        created_count: int = 0

        # In fingerprint order, across the batches too: see _by_fingerprint
        tracks_sorted = sorted(user_tracks, key=lambda user_track: self._by_fingerprint(user_track.track))
        for chunk in itertools.batched(tracks_sorted, batch_size, strict=False):
            track_ids = await self._upsert_tracks([user_track.track for user_track in chunk])

            # The user's tracks point to the catalog's rows, which may be older than the entities
            linked = {
                track_ids[user_track.track.fingerprint]: dataclasses.replace(
                    user_track,
                    track=dataclasses.replace(user_track.track, id=track_ids[user_track.track.fingerprint]),
                )
                for user_track in chunk
            }

            for row in await self._upsert_user_tracks(list(linked.values())):
                user_track = linked[row.track_id]
                tracks_saved[user_track.track.fingerprint] = dataclasses.replace(user_track, id=row.id)
                created_count += row.was_created

        return tracks_saved, created_count

    async def bulk_update(self, tracks: list[Track], fields: frozenset[EnrichField]) -> None:
        columns = {self._ENRICH_FIELD_TO_COLUMN[field] for field in fields}

        stmt = (
            update(TrackModel)
            .where(TrackModel.id == bindparam("track_id"))
            .values({column: self._tags_unless_missing(column) for column in columns})
        )

        # On the connection: the session takes an UPDATE of many rows by primary key only, without SQL expressions
        connection = await self.session.connection()
        await connection.execute(
            stmt,
            [
                {"track_id": track.id, **{f"new_{column}": getattr(track, column) for column in columns}}
                for track in sorted(tracks, key=self._by_fingerprint)
            ],
        )

    async def rate(self, user_id: uuid.UUID, user_track_id: uuid.UUID, score: int) -> None:
        stmt = (
            update(UserTrackModel)
            .where(UserTrackModel.id == user_track_id, UserTrackModel.user_id == user_id)
            .values(score=score, rating_skipped=False)
            .returning(UserTrackModel.id)
        )
        result = await self.session.execute(stmt)
        if result.scalar_one_or_none() is None:
            raise TrackNotFoundError()

    async def skip_rating(self, user_id: uuid.UUID, user_track_id: uuid.UUID) -> None:
        stmt = (
            update(UserTrackModel)
            .where(UserTrackModel.id == user_track_id, UserTrackModel.user_id == user_id)
            .values(rating_skipped=True)
            .returning(UserTrackModel.id)
        )
        result = await self.session.execute(stmt)
        if result.scalar_one_or_none() is None:
            raise TrackNotFoundError()

    async def reset_score(self, user_id: uuid.UUID, source: TrackSource | None) -> int:
        stmt = (
            update(UserTrackModel)
            .where(UserTrackModel.user_id == user_id)
            .where(or_(UserTrackModel.score.is_not(None), UserTrackModel.rating_skipped))
            .values(score=None, rating_skipped=False)
            .returning(UserTrackModel.id)
        )

        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))

        result = await self.session.execute(stmt)

        return len(result.scalars().all())

    async def delete(
        self,
        user_id: uuid.UUID,
        user_track_ids: list[uuid.UUID],
        provider: MusicProvider | None = None,
    ) -> int:
        stmt = delete(UserTrackModel).where(
            UserTrackModel.user_id == user_id,
            UserTrackModel.id == any_(bindparam("user_track_ids", user_track_ids, type_=ARRAY(Uuid))),
        )
        if provider is not None:
            stmt = stmt.where(self._track_linked_to(provider))

        result = await self.session.execute(stmt)
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def purge(self, user_id: uuid.UUID, provider: MusicProvider | None = None) -> int:
        stmt = delete(UserTrackModel).where(UserTrackModel.user_id == user_id)
        if provider is not None:
            stmt = stmt.where(self._track_linked_to(provider))

        result = await self.session.execute(stmt)
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def _upsert_tracks(self, tracks: list[Track]) -> dict[str, uuid.UUID]:
        """Adds the tracks the catalog lacks, and returns the catalog's ID of each one by fingerprint.

        The catalog is shared: on a conflict, the name, the artists, the album and the tags stay as they are, so that
        no user changes them for the others. Only the links grow.
        """
        # Accepted risk: nothing checks the link of an import against the provider, and the first one is the one played
        # for every listener: a forged export could link a track new to the catalog to another song.
        columns = TrackModel.__table__.columns
        rows = [TrackModel.from_entity(track) for track in tracks]

        stmt = (
            pg_insert(TrackModel)
            .values([{column.key: getattr(row, column.key) for column in columns} for row in rows])
            .on_conflict_do_update(
                index_elements=["fingerprint"],
                set_={"provider_links": self._MERGE_PROVIDER_LINKS},
            )
            .returning(TrackModel.fingerprint, TrackModel.id)
        )

        # Keyed by fingerprint: PostgreSQL does not guarantee that RETURNING follows the VALUES order.
        return {row.fingerprint: row.id for row in await self.session.execute(stmt)}

    async def _upsert_user_tracks(self, user_tracks: list[UserTrack]) -> Sequence[Row[uuid.UUID, uuid.UUID, bool]]:
        """Adds the tracks to their user's library, and returns `track_id`, `id` and `was_created` of each row."""
        columns = UserTrackModel.__table__.columns
        rows = [UserTrackModel.from_entity(user_track) for user_track in user_tracks]

        stmt = pg_insert(UserTrackModel).values(
            [{column.key: getattr(row, column.key) for column in columns} for row in rows]
        )

        upsert_stmt = stmt.on_conflict_do_update(
            index_elements=["user_id", "track_id"],
            # A re-import never overwrites the user's decisions: a rating is only filled in, its skip never touched
            set_={
                "source": UserTrackModel.source.op("|")(stmt.excluded.source),
                "score": func.coalesce(UserTrackModel.score, stmt.excluded.score),
            },
        ).returning(
            UserTrackModel.track_id,
            UserTrackModel.id,
            literal_column("xmax = 0", Boolean).label("was_created"),
        )

        return (await self.session.execute(upsert_stmt)).all()

    @staticmethod
    def _tags_unless_missing(column: str) -> ColumnElement[list[str]]:
        """The new tags of a track, or those it has when there is no new one.

        Decided by the statement, not from the track read earlier: another run may have tagged it since.
        """
        new_tags: ColumnElement[Any] = bindparam(f"new_{column}", type_=ARRAY(String))
        if column != "locales":
            new_tags = func.nullif(new_tags, literal_column("'{}'"))

        return func.coalesce(new_tags, getattr(TrackModel, column))

    @staticmethod
    def _by_fingerprint(track: Track) -> str:
        """The order of every write to the catalog: two transactions writing the same tracks lock them in the same
        order, so that one waits for the other, where opposite orders would end in a deadlock."""
        return track.fingerprint

    @classmethod
    def _catalog_conditions(
        cls,
        fingerprints: list[str] | None,
        missing_fields: frozenset[EnrichField] | None,
    ) -> list[ColumnElement[bool]]:
        conditions = []

        if fingerprints is not None:
            # One array, not one parameter each: the file of a whole catalog goes past what a statement takes
            conditions.append(
                TrackModel.fingerprint == any_(bindparam("fingerprints", fingerprints, type_=ARRAY(String)))
            )

        if missing_fields is not None:
            conditions.append(
                or_(*(cls._missing_condition(field) for field in EnrichField if field in missing_fields))
            )

        return conditions

    @staticmethod
    def _unclaimed_condition() -> ColumnElement[bool]:
        return or_(TrackModel.enrich_retry_at.is_(None), TrackModel.enrich_retry_at <= func.now())

    @staticmethod
    def _locked_by_fingerprint(track_ids: list[uuid.UUID], skip_locked: bool) -> Select[uuid.UUID]:
        """The tracks, locked in the order of `_by_fingerprint`, for a write by a statement rather than by entity."""
        return (
            select(TrackModel.id)
            .where(TrackModel.id == any_(bindparam("track_ids", track_ids, type_=ARRAY(Uuid))))
            .order_by(TrackModel.fingerprint)
            .with_for_update(skip_locked=skip_locked)
        )

    @classmethod
    def _track_linked_to(cls, provider: MusicProvider) -> ColumnElement[bool]:
        """`_filter_by_provider` for a statement on the user's tracks alone, with no join: a DELETE."""
        return UserTrackModel.track_id.in_(select(TrackModel.id).where(cls._filter_by_provider(provider)))

    @staticmethod
    def _filter_by_provider(provider: MusicProvider) -> ColumnElement[bool]:
        return TrackModel.provider_links.contains([{"provider": provider.value}])

    @staticmethod
    def _filter_by_primary_artist(artist_name: str) -> ColumnElement[bool]:
        return func.lower(TrackModel.artists[0].as_string()) == artist_name.lower()

    @staticmethod
    def _filter_by_source(source: TrackSource) -> ColumnElement[bool]:
        return UserTrackModel.source.op("&")(int(source)) != 0

    @classmethod
    def _missing_condition(cls, field: EnrichField) -> ColumnElement[bool]:
        """A track not enriched for `field`; an empty locale list is enriched (no lyrics), unlike a NULL one."""
        if field == EnrichField.LOCALE:
            return TrackModel.locales.is_(None)
        column = getattr(TrackModel, cls._ENRICH_FIELD_TO_COLUMN[field])
        return func.array_length(column, 1).is_(None)

    @staticmethod
    def _rated_condition(score_min: int | None, score_max: int | None) -> ColumnElement[bool]:
        conditions: list[ColumnElement[bool]] = [UserTrackModel.score.is_not(None)]

        if score_min is not None:
            conditions.append(UserTrackModel.score >= score_min)
        if score_max is not None:
            conditions.append(UserTrackModel.score <= score_max)

        return and_(*conditions)

    @classmethod
    def _stats_columns(
        cls,
        plays: LateralFromClause,
        score_min: int | None,
        score_max: int | None,
    ) -> list[Label[int]]:
        """The totals of a group of tracks: count, plays, and the ratings in the score range."""
        rated = cls._rated_condition(score_min, score_max)
        return [
            func.count().label("track_count"),
            # sum() of integers is a numeric in PostgreSQL
            func.coalesce(func.sum(plays.c.played_count), 0).cast(BigInteger).label("plays_count"),
            func.count().filter(rated).label("rated_count"),
            func.coalesce(func.sum(UserTrackModel.score).filter(rated), 0).cast(BigInteger).label("rated_sum"),
        ]
