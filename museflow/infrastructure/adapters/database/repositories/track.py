import dataclasses
import uuid
from datetime import date
from typing import Any
from typing import Final

from sqlalchemy import BigInteger
from sqlalchemy import Boolean
from sqlalchemy import ColumnElement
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
from museflow.domain.entities.track import Track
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
from museflow.infrastructure.adapters.database.repositories.track_play import TrackPlaySQLRepository


class TrackSQLRepository(TrackRepository):
    _ENRICH_FIELD_TO_COLUMN: Final[dict[EnrichField, str]] = {
        EnrichField.GENRE: "genres",
        EnrichField.MOOD: "moods",
        EnrichField.LOCALE: "locales",
    }
    # What a field holds before any enrichment: an empty locales list is an answer (no sung language), only NULL is not
    _ENRICH_FIELD_CLEARED: Final[dict[EnrichField, list[str] | None]] = {
        EnrichField.GENRE: [],
        EnrichField.MOOD: [],
        EnrichField.LOCALE: None,
    }
    # The links already held, then the incoming ones they don't hold yet: a re-import adds no duplicate, and the
    # first link of a provider, the one a track plays from, stays first.
    _MERGE_PROVIDER_LINKS: Final[TextClause] = text(
        "museflow_track.provider_links || (SELECT COALESCE(jsonb_agg(elem), '[]'::jsonb) "
        "FROM jsonb_array_elements(excluded.provider_links) AS elem "
        "WHERE NOT museflow_track.provider_links @> jsonb_build_array(elem))"
    )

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
        exclude_skipped: bool = False,
        score_skipped_only: bool = False,
        artist_name: str | None = None,
        played_first_min: date | None = None,
        played_first_max: date | None = None,
        played_last_min: date | None = None,
        played_last_max: date | None = None,
        exclude_ids: list[uuid.UUID] | None = None,
        fingerprints: list[str] | None = None,
        titles: list[str] | None = None,
        missing_fields: frozenset[EnrichField] | None = None,
        genres: list[GenreTag] | None = None,
        moods: list[MoodTag] | None = None,
        locales: list[LocaleCode] | None = None,
        order: TrackOrdering | None = None,
        offset: int | None = None,
        limit: int | None = None,
    ) -> list[Track]:
        plays = TrackPlaySQLRepository.plays_summary(TrackModel)
        stmt = (
            select(TrackModel, plays.c.played_count, plays.c.played_at_first, plays.c.played_at_last)
            .join(plays, true())
            .where(TrackModel.user_id == user_id)
        )

        # Filtering
        if provider is not None:
            stmt = stmt.where(self._filter_by_provider(provider))
        if min_score is not None:
            stmt = stmt.where(TrackModel.score >= min_score)
        if max_score is not None:
            stmt = stmt.where(TrackModel.score <= max_score)
        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))
        if unrated_only:
            stmt = stmt.where(TrackModel.score.is_(None))
        if exclude_skipped:
            stmt = stmt.where(TrackModel.score_skipped.is_(False))
        if score_skipped_only:
            stmt = stmt.where(TrackModel.score_skipped.is_(True))
        if artist_name is not None:
            stmt = stmt.where(self._filter_by_primary_artist(artist_name))
        if played_first_min is not None:
            stmt = stmt.where(func.date(plays.c.played_at_first) >= played_first_min)
        if played_first_max is not None:
            stmt = stmt.where(func.date(plays.c.played_at_first) <= played_first_max)
        if played_last_min is not None:
            stmt = stmt.where(func.date(plays.c.played_at_last) >= played_last_min)
        if played_last_max is not None:
            stmt = stmt.where(func.date(plays.c.played_at_last) <= played_last_max)
        if exclude_ids:
            stmt = stmt.where(TrackModel.id.notin_(exclude_ids))
        if fingerprints is not None:
            stmt = stmt.where(TrackModel.fingerprint.in_(fingerprints))
        if titles is not None:
            stmt = stmt.where(func.split_part(TrackModel.fingerprint, "|", 1).in_(titles))
        if missing_fields:
            stmt = stmt.where(
                or_(*(self._missing_condition(field) for field in EnrichField if field in missing_fields))
            )
        if genres is not None:
            stmt = stmt.where(TrackModel.genres.overlap([g.value for g in genres]))
        if moods is not None:
            stmt = stmt.where(TrackModel.moods.overlap([m.value for m in moods]))
        if locales is not None:
            stmt = stmt.where(TrackModel.locales.overlap(locales))

        # Ordering
        if order is None and min_score is not None:
            stmt = stmt.order_by(TrackModel.score.desc().nulls_last())
        else:
            for order_by, sort_order in order or [(TrackOrderBy.CREATED_AT, SortOrder.ASC)]:
                if order_by == TrackOrderBy.RANDOM:
                    stmt = stmt.order_by(func.random())
                    break  # RANDOM cannot be combined with further columns

                # The play data comes from the plays, the primary artist from the JSON array, the others from the track
                column: ColumnElement[Any]
                if order_by.value in plays.c:
                    column = plays.c[order_by.value]
                elif order_by == TrackOrderBy.ARTIST:
                    column = TrackModel.artists[0].as_string()
                else:
                    column = getattr(TrackModel, order_by.value)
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
            track_db.to_entity(played_count=played_count, played_at_first=first, played_at_last=last)
            for track_db, played_count, first, last in rows
        ]

    async def count(
        self,
        user_id: uuid.UUID,
        source: TrackSource | None = None,
        unrated_only: bool = False,
        exclude_skipped: bool = False,
        artist_name: str | None = None,
    ) -> int:
        stmt = select(func.count()).select_from(TrackModel).where(TrackModel.user_id == user_id)

        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))
        if unrated_only:
            stmt = stmt.where(TrackModel.score.is_(None))
        if exclude_skipped:
            stmt = stmt.where(TrackModel.score_skipped.is_(False))
        if artist_name is not None:
            stmt = stmt.where(self._filter_by_primary_artist(artist_name))

        return (await self.session.execute(stmt)).scalar_one()

    async def search(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider | None = None,
        artist: str | None = None,
        name: str | None = None,
        source: TrackSource | None = None,
        track_id: uuid.UUID | None = None,
        after: TrackPageKey | None = None,
        limit: int | None = None,
    ) -> list[Track]:
        plays = TrackPlaySQLRepository.plays_summary(TrackModel)
        stmt = (
            select(TrackModel, plays.c.played_count, plays.c.played_at_first, plays.c.played_at_last)
            .join(plays, true())
            .where(TrackModel.user_id == user_id)
            # The order of the index on (user_id, name, id): a page reads from its key on, with no sort
            .order_by(TrackModel.name, TrackModel.id)
        )

        if provider is not None:
            stmt = stmt.where(self._filter_by_provider(provider))
        # Escaped: a `%` or a `_` the user types is a character to find, not a wildcard
        if artist is not None:
            stmt = stmt.where(TrackModel.artists[0].as_string().icontains(artist, autoescape=True))
        if name is not None:
            stmt = stmt.where(TrackModel.name.icontains(name, autoescape=True))
        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))
        if track_id is not None:
            stmt = stmt.where(TrackModel.id == track_id)
        if after is not None:
            stmt = stmt.where(tuple_(TrackModel.name, TrackModel.id) > tuple_(after.name, after.id))
        if limit is not None:
            stmt = stmt.limit(limit)

        rows = (await self.session.execute(stmt)).all()
        return [
            track_db.to_entity(played_count=played_count, played_at_first=first, played_at_last=last)
            for track_db, played_count, first, last in rows
        ]

    async def get_known_identifiers(
        self,
        user_id: uuid.UUID,
        fingerprints: list[str],
    ) -> TrackKnownIdentifiers:
        stmt = select(TrackModel.fingerprint).where(
            TrackModel.user_id == user_id,
            TrackModel.fingerprint.in_(fingerprints),
        )

        result = await self.session.execute(stmt)
        known_fingerprints = frozenset(row.fingerprint for row in result.fetchall())

        return TrackKnownIdentifiers(fingerprints=known_fingerprints)

    async def get_covered_artists(self, user_id: uuid.UUID, limit: int) -> dict[str, int]:
        artist = TrackModel.artists[0].as_string()
        tracks_count = func.count()
        stmt = (
            select(artist, tracks_count)
            .where(TrackModel.user_id == user_id)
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
        plays = TrackPlaySQLRepository.plays_summary(TrackModel)
        artist = TrackModel.artists[0].as_string()

        stmt = (
            select(artist.label("artist"), *self._stats_columns(plays, score_min, score_max))
            .join(plays, true())
            .where(TrackModel.user_id == user_id)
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

        plays = TrackPlaySQLRepository.plays_summary(TrackModel)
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
            .select_from(TrackModel)
            .join(tags, true())
            .join(plays, true())
            .where(TrackModel.user_id == user_id)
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
        stmt = select(
            func.count().label("track_count"),
            func.count().filter(rated).label("rated_count"),
            func.coalesce(func.sum(TrackModel.score).filter(rated), 0).cast(BigInteger).label("rated_sum"),
            func.count().filter(self._missing_condition(field)).label("unenriched_count"),
        ).where(TrackModel.user_id == user_id)
        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))

        row = (await self.session.execute(stmt)).one()
        return LibraryStats(
            track_count=row.track_count,
            rated_count=row.rated_count,
            rated_sum=row.rated_sum,
            unenriched_count=row.unenriched_count,
        )

    async def bulk_upsert(self, tracks: list[Track], batch_size: int) -> tuple[dict[str, uuid.UUID], int]:
        # Keyed by fingerprint: PostgreSQL does not guarantee that RETURNING follows the VALUES order.
        track_ids: dict[str, uuid.UUID] = {}
        created_count: int = 0

        index_elements: list[str] = ["user_id", "fingerprint"]
        # A re-import never overwrites the user's decisions nor the enrichment
        index_excluded: list[str] = ["id", "score_skipped", "genres", "moods", "locales"] + index_elements

        # The play data is computed from the plays, saved on their own, and the album year only comes from the
        # provider catalogue: a track never writes them.
        computed = ("played_at_first", "played_at_last", "played_count", "album_year")
        tracks_dicts: list[dict[str, Any]] = [
            {key: value for key, value in dataclasses.asdict(track).items() if key not in computed} for track in tracks
        ]

        total: int = len(tracks_dicts)
        for offset in range(0, total, batch_size):
            tracks_chunk = tracks_dicts[offset : offset + batch_size]

            stmt = pg_insert(TrackModel).values(tracks_chunk)
            excluded = stmt.excluded

            upsert_stmt = stmt.on_conflict_do_update(
                index_elements=index_elements,
                set_={
                    key: (
                        getattr(TrackModel, key).op("|")(excluded[key])
                        if key == "source"
                        else func.coalesce(getattr(TrackModel, key), excluded[key])
                        if key == "score"
                        else self._MERGE_PROVIDER_LINKS
                        if key == "provider_links"
                        else excluded[key]
                    )
                    for key in tracks_chunk[0]
                    if key not in index_excluded
                },
            ).returning(
                TrackModel.fingerprint,
                TrackModel.id,
                literal_column("xmax = 0", Boolean).label("was_created"),
            )

            results = await self.session.execute(upsert_stmt)
            rows = results.all()

            track_ids.update({row.fingerprint: row.id for row in rows})
            created_count += sum(row.was_created for row in rows)

        return track_ids, created_count

    async def bulk_update(self, tracks: list[Track], fields: frozenset[EnrichField]) -> None:
        columns = {self._ENRICH_FIELD_TO_COLUMN[f] for f in fields}

        await self.session.execute(
            update(TrackModel),
            [{"id": t.id, **{col: getattr(t, col) for col in columns}} for t in tracks],
        )

    async def rate(self, user_id: uuid.UUID, track_id: uuid.UUID, score: int) -> None:
        stmt = (
            update(TrackModel)
            .where(TrackModel.id == track_id, TrackModel.user_id == user_id)
            .values(score=score, score_skipped=False)
            .returning(TrackModel.id)
        )
        result = await self.session.execute(stmt)
        if result.scalar_one_or_none() is None:
            raise TrackNotFoundError()

    async def skip(self, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        stmt = (
            update(TrackModel)
            .where(TrackModel.id == track_id, TrackModel.user_id == user_id)
            .values(score_skipped=True)
            .returning(TrackModel.id)
        )
        result = await self.session.execute(stmt)
        if result.scalar_one_or_none() is None:
            raise TrackNotFoundError()

    async def reset_score(self, user_id: uuid.UUID, source: TrackSource | None) -> int:
        stmt = (
            update(TrackModel)
            .where(TrackModel.user_id == user_id)
            .where(or_(TrackModel.score.is_not(None), TrackModel.score_skipped))
            .values(score=None, score_skipped=False)
            .returning(TrackModel.id)
        )

        if source is not None:
            stmt = stmt.where(self._filter_by_source(source))

        result = await self.session.execute(stmt)

        return len(result.scalars().all())

    async def reset_enrichment(self, user_id: uuid.UUID, fields: frozenset[EnrichField]) -> int:
        stmt = (
            update(TrackModel)
            .where(TrackModel.user_id == user_id)
            .values({self._ENRICH_FIELD_TO_COLUMN[field]: self._ENRICH_FIELD_CLEARED[field] for field in fields})
            .returning(TrackModel.id)
        )

        result = await self.session.execute(stmt)

        return len(result.scalars().all())

    async def unlink_provider(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider,
        track_ids: list[uuid.UUID] | None = None,
    ) -> list[uuid.UUID]:
        stmt = (
            update(TrackModel)
            .where(
                TrackModel.user_id == user_id,
                self._filter_by_provider(provider),
            )
            .values(
                provider_links=text(
                    "(SELECT COALESCE(jsonb_agg(elem), '[]'::jsonb) "
                    "FROM jsonb_array_elements(museflow_track.provider_links) AS elem "
                    "WHERE elem->>'provider' != :provider)"
                ).bindparams(provider=provider.value)
            )
            .returning(TrackModel.id, func.jsonb_array_length(TrackModel.provider_links).label("links_left"))
        )
        if track_ids is not None:
            stmt = stmt.where(TrackModel.id == any_(bindparam("track_ids", track_ids, type_=ARRAY(Uuid))))

        result = await self.session.execute(stmt)
        return [row.id for row in result if row.links_left == 0]

    async def delete(self, user_id: uuid.UUID, track_ids: list[uuid.UUID]) -> int:
        stmt = delete(TrackModel).where(
            TrackModel.user_id == user_id, TrackModel.id == any_(bindparam("track_ids", track_ids, type_=ARRAY(Uuid)))
        )

        result = await self.session.execute(stmt)
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def purge(self, user_id: uuid.UUID) -> int:
        stmt = delete(TrackModel).where(TrackModel.user_id == user_id)

        result = await self.session.execute(stmt)
        return int(result.rowcount)  # type: ignore[attr-defined]

    @staticmethod
    def _filter_by_provider(provider: MusicProvider) -> TextClause:
        return text(
            "EXISTS (SELECT 1 FROM jsonb_array_elements(museflow_track.provider_links) AS elem "
            "WHERE elem->>'provider' = :provider)"
        ).bindparams(provider=provider.value)

    @staticmethod
    def _filter_by_primary_artist(artist_name: str) -> ColumnElement[bool]:
        return func.lower(TrackModel.artists[0].as_string()) == artist_name.lower()

    @staticmethod
    def _filter_by_source(source: TrackSource) -> ColumnElement[bool]:
        return TrackModel.source.op("&")(int(source)) != 0

    @classmethod
    def _missing_condition(cls, field: EnrichField) -> ColumnElement[bool]:
        """A track not enriched for `field`; an empty locale list is enriched (no lyrics), unlike a NULL one."""
        if field == EnrichField.LOCALE:
            return TrackModel.locales.is_(None)
        column = getattr(TrackModel, cls._ENRICH_FIELD_TO_COLUMN[field])
        return func.array_length(column, 1).is_(None)

    @staticmethod
    def _rated_condition(score_min: int | None, score_max: int | None) -> ColumnElement[bool]:
        conditions: list[ColumnElement[bool]] = [TrackModel.score.is_not(None)]

        if score_min is not None:
            conditions.append(TrackModel.score >= score_min)
        if score_max is not None:
            conditions.append(TrackModel.score <= score_max)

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
            func.coalesce(func.sum(TrackModel.score).filter(rated), 0).cast(BigInteger).label("rated_sum"),
        ]
