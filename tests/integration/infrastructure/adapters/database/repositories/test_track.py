import asyncio
import dataclasses
import operator
import uuid
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

import pytest

from museflow.application.outputs.pagination import TrackPageKey
from museflow.application.outputs.stats import ArtistStats
from museflow.application.outputs.stats import LibraryStats
from museflow.application.outputs.stats import TagStats
from museflow.application.ports.repositories.track import TrackRepository
from museflow.application.ports.repositories.track_play import TrackPlayRepository
from museflow.domain.const import TRACK_NAME_MAX_LENGTH
from museflow.domain.const import TRACK_PROVIDER_LINKS_MAX
from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import UserTrack
from museflow.domain.entities.user import User
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTag
from museflow.domain.enums import GenreTier
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import SortOrder
from museflow.domain.enums import TrackOrderBy
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import TrackNotFoundError
from museflow.domain.value_objects.track import TrackPlay
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import UserTrackModel
from museflow.infrastructure.adapters.database.repositories.track import TrackSQLRepository

from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.unit.factories.entities.track import TrackFactory
from tests.unit.factories.entities.track import UserTrackFactory


class TestTrackSQLRepository:
    @pytest.fixture
    async def tracks(self, user: User) -> list[UserTrack]:
        return [await UserTrackModelFactory.create_entity_async(user_id=user.id) for _ in range(10)]

    @pytest.fixture
    async def tracks_other(self) -> list[UserTrack]:
        other_user_db = await UserModelFactory.create_async()
        return [await UserTrackModelFactory.create_entity_async(user_id=other_user_db.id) for _ in range(2)]

    @pytest.fixture
    def tracks_create(self, user: User) -> list[UserTrack]:
        # The album year is never saved
        return [UserTrackFactory.build(user_id=user.id, track=TrackFactory.build(album_year=None)) for _ in range(10)]

    async def test__get_list__none(self, user: User, track_repository: TrackRepository) -> None:
        track_list = await track_repository.get_list(user.id)
        assert len(track_list) == 0

    async def test__get_list__filtering__user(
        self,
        user: User,
        tracks: list[UserTrack],
        tracks_other: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        track_list = await track_repository.get_list(user.id)

        assert len(track_list) == len(tracks)
        assert {t.id for t in track_list} == {t.id for t in tracks}
        assert set([t.user_id for t in track_list]) == {user.id}

    async def test__get_list__filtering__provider(
        self,
        user: User,
        tracks: list[UserTrack],
        tracks_other: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        track_list = await track_repository.get_list(user.id, provider=MusicProvider.SPOTIFY)

        assert len(track_list) == len(tracks)
        assert {t.id for t in track_list} == {t.id for t in tracks}
        assert all(any(link.provider == MusicProvider.SPOTIFY for link in t.track.provider_links) for t in track_list)

    async def test__get_list__filtering__source(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        history_db = await UserTrackModelFactory.create_async(user_id=user.id, source=int(TrackSource.HISTORY))
        discovery_db = await UserTrackModelFactory.create_async(user_id=user.id, source=int(TrackSource.DISCOVERY))
        both_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.HISTORY | TrackSource.DISCOVERY)
        )

        history_list = await track_repository.get_list(user.id, source=TrackSource.HISTORY)
        assert {t.id for t in history_list} == {history_db.id, both_db.id}

        discovery_list = await track_repository.get_list(user.id, source=TrackSource.DISCOVERY)
        assert {t.id for t in discovery_list} == {discovery_db.id, both_db.id}

    async def test__get_list__filtering__max_score(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        low_db = await UserTrackModelFactory.create_async(user_id=user.id, score=4)
        await UserTrackModelFactory.create_async(user_id=user.id, score=8)

        result = await track_repository.get_list(user.id, max_score=5)
        assert [t.id for t in result] == [low_db.id]

    async def test__get_list__filtering__unrated_only(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        unrated_db = await UserTrackModelFactory.create_async(user_id=user.id, score=None)
        await UserTrackModelFactory.create_async(user_id=user.id, score=7)

        unrated_list = await track_repository.get_list(user.id, unrated_only=True)
        assert [t.id for t in unrated_list] == [unrated_db.id]

    async def test__get_catalog__whoever_listens(self, track_repository: TrackRepository) -> None:
        shared_db = await TrackModelFactory.create_async()
        await UserTrackModelFactory.create_async(track_id=shared_db.id)
        await UserTrackModelFactory.create_async(track_id=shared_db.id)
        orphan_db = await TrackModelFactory.create_async()

        result = await track_repository.get_catalog()

        assert {track.id for track in result} == {shared_db.id, orphan_db.id}
        assert len(result) == 2

    async def test__get_catalog__fingerprints(self, track_repository: TrackRepository) -> None:
        track_db = await TrackModelFactory.create_async()
        await TrackModelFactory.create_async()

        assert await track_repository.get_catalog(fingerprints=[track_db.fingerprint, "unknown"]) == [
            track_db.to_entity()
        ]
        assert await track_repository.get_catalog(fingerprints=[]) == []

    async def test__get_catalog__limit(self, track_repository: TrackRepository) -> None:
        for _ in range(2):
            await TrackModelFactory.create_async()

        assert len(await track_repository.get_catalog(limit=1)) == 1

    async def test__get_catalog__missing_fields__locale__null_eligible_empty_list_not(
        self,
        track_repository: TrackRepository,
    ) -> None:
        never_enriched_db = await TrackModelFactory.create_async(locales=None)
        await TrackModelFactory.create_async(locales=[])
        await TrackModelFactory.create_async(locales=["fr"])

        result = await track_repository.get_catalog(missing_fields=frozenset({EnrichField.LOCALE}))
        assert [track.id for track in result] == [never_enriched_db.id]

    async def test__rank_for_enrichment__score_order(self, track_repository: TrackRepository) -> None:
        first_db, second_db = [await UserModelFactory.create_async() for _ in range(2)]
        tracks_db = [await TrackModelFactory.create_async() for _ in range(5)]
        # (listener, track, plays): track 2 is first's 3rd and second's 1st, so it scores 1/3 + 1
        for user_db, index, played_count in [
            (first_db, 0, 3),
            (first_db, 1, 2),
            (first_db, 2, 1),
            (second_db, 2, 5),
            (second_db, 3, 1),
        ]:
            await UserTrackModelFactory.create_async(
                user_id=user_db.id, track_id=tracks_db[index].id, played_count=played_count
            )

        result = await track_repository.rank_for_enrichment()

        # Tracks 1 and 3 both score 1/2: the oldest first; track 4 has no listener
        assert result == [tracks_db[index].id for index in (2, 0, 1, 3, 4)]

    async def test__rank_for_enrichment__max_tracks_per_listener(self, track_repository: TrackRepository) -> None:
        first_db, second_db = [await UserModelFactory.create_async() for _ in range(2)]
        tracks_db = [await TrackModelFactory.create_async() for _ in range(4)]
        for user_db, index, played_count in [
            (first_db, 0, 3),
            (first_db, 1, 2),
            (second_db, 1, 5),
            (second_db, 2, 1),
        ]:
            await UserTrackModelFactory.create_async(
                user_id=user_db.id, track_id=tracks_db[index].id, played_count=played_count
            )

        result = await track_repository.rank_for_enrichment(max_tracks_per_listener=1)

        # Each listener's favourite; neither the 2nd ones nor the track without a listener
        assert result == [tracks_db[0].id, tracks_db[1].id]

    async def test__rank_for_enrichment__listener(self, track_repository: TrackRepository) -> None:
        listener_db, other_db = [await UserModelFactory.create_async() for _ in range(2)]
        tracks_db = [await TrackModelFactory.create_async() for _ in range(5)]
        for user_db, index, played_count in [
            (listener_db, 0, 1),
            (listener_db, 1, 3),
            (listener_db, 2, 2),
            (other_db, 0, 9),
            (other_db, 3, 5),
        ]:
            await UserTrackModelFactory.create_async(
                user_id=user_db.id, track_id=tracks_db[index].id, played_count=played_count
            )

        result = await track_repository.rank_for_enrichment(listener_id=listener_db.id, limit=2)

        # By the plays of the listener alone: the other's favourite, track 0, stays their last
        assert result == [tracks_db[1].id, tracks_db[2].id]
        # Neither the other's track nor the one without a listener
        result = await track_repository.rank_for_enrichment(listener_id=listener_db.id)
        assert result == [tracks_db[index].id for index in (1, 2, 0)]

    async def test__rank_for_enrichment__claimed__left_out(self, track_repository: TrackRepository) -> None:
        free_db = await TrackModelFactory.create_async()
        expired_db = await TrackModelFactory.create_async(enrich_retry_at=datetime.now(UTC) - timedelta(minutes=1))
        await TrackModelFactory.create_async(enrich_retry_at=datetime.now(UTC) + timedelta(hours=1))

        result = await track_repository.rank_for_enrichment()

        assert result == [free_db.id, expired_db.id]

    async def test__rank_for_enrichment__filters(self, track_repository: TrackRepository) -> None:
        missing_db, missing_later_db, tagged_db = [
            await TrackModelFactory.create_async(locales=locales) for locales in (None, None, ["fr"])
        ]
        await TrackModelFactory.create_async(locales=None)

        result = await track_repository.rank_for_enrichment(
            missing_fields=frozenset({EnrichField.LOCALE}),
            fingerprints=[missing_db.fingerprint, missing_later_db.fingerprint, tagged_db.fingerprint],
            limit=1,
        )

        assert result == [missing_db.id]

    async def test__claim_for_enrichment__nominal(
        self,
        async_session_db: AsyncSession,
        track_repository: TrackRepository,
    ) -> None:
        free_db = await TrackModelFactory.create_async()
        held_db = await TrackModelFactory.create_async(enrich_retry_at=datetime.now(UTC) + timedelta(hours=1))
        until = datetime.now(UTC) + timedelta(days=1)

        result = await track_repository.claim_for_enrichment([free_db.id, held_db.id], until=until)

        assert result == [free_db.to_entity()]
        stmt = select(TrackModel.enrich_retry_at).where(TrackModel.id == free_db.id)
        assert (await async_session_db.execute(stmt)).scalar_one() == until

    async def test__claim_for_enrichment__enriched_since_the_ranking__skipped(
        self,
        track_repository: TrackRepository,
    ) -> None:
        # Another run enriched it and freed it
        track_db = await TrackModelFactory.create_async(locales=["fr"])

        result = await track_repository.claim_for_enrichment(
            [track_db.id],
            until=datetime.now(UTC) + timedelta(days=1),
            missing_fields=frozenset({EnrichField.LOCALE}),
        )

        assert result == []

    async def test__release_for_enrichment__nominal(
        self,
        async_session_db: AsyncSession,
        track_repository: TrackRepository,
    ) -> None:
        until = datetime.now(UTC) + timedelta(hours=1)
        track_db = await TrackModelFactory.create_async(enrich_retry_at=until)

        await track_repository.release_for_enrichment([track_db.id], until=until)

        stmt = select(TrackModel.enrich_retry_at).where(TrackModel.id == track_db.id)
        assert (await async_session_db.execute(stmt)).scalar_one() is None

    async def test__release_for_enrichment__taken_over__kept(
        self,
        async_session_db: AsyncSession,
        track_repository: TrackRepository,
    ) -> None:
        # The batch's hold expired, and another run claimed the track since
        other_until = datetime.now(UTC) + timedelta(days=1)
        track_db = await TrackModelFactory.create_async(enrich_retry_at=other_until)

        await track_repository.release_for_enrichment([track_db.id], until=datetime.now(UTC) - timedelta(hours=1))

        stmt = select(TrackModel.enrich_retry_at).where(TrackModel.id == track_db.id)
        assert (await async_session_db.execute(stmt)).scalar_one() == other_until

    async def test__get_list__filtering__locales__overlap(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        duet_db = await UserTrackModelFactory.create_async(user_id=user.id, locales=["fr", "en"])
        await UserTrackModelFactory.create_async(user_id=user.id, locales=["de"])
        await UserTrackModelFactory.create_async(user_id=user.id, locales=[])
        await UserTrackModelFactory.create_async(user_id=user.id, locales=None)

        result = await track_repository.get_list(user.id, locales=["en"])
        assert [t.id for t in result] == [duet_db.id]

    async def test__get_list__filtering__artist_name(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        target_db = await UserTrackModelFactory.create_async(user_id=user.id, artists=["Radiohead"])
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Other Artist"])

        result = await track_repository.get_list(user.id, artist_name="Radiohead")
        assert [t.id for t in result] == [target_db.id]

        result_ci = await track_repository.get_list(user.id, artist_name="radiohead")
        assert [t.id for t in result_ci] == [target_db.id]

    async def test__get_list__min_score_with_explicit_order__order_wins(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        low_played = await UserTrackModelFactory.create_async(user_id=user.id, score=8, played_count=1)
        high_played = await UserTrackModelFactory.create_async(user_id=user.id, score=5, played_count=10)

        result = await track_repository.get_list(
            user.id,
            min_score=5,
            order=[(TrackOrderBy.PLAYED_COUNT, SortOrder.DESC)],
        )

        assert [t.id for t in result] == [high_played.id, low_played.id]

    async def test__get_list__exclude_ids(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        kept = await UserTrackModelFactory.create_async(user_id=user.id)
        excluded = await UserTrackModelFactory.create_async(user_id=user.id)

        result = await track_repository.get_list(user.id, exclude_ids=[excluded.id])

        assert [t.id for t in result] == [kept.id]

    async def test__get_list__titles(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        """A title matches whatever the artists and their order: only the fingerprint's title part counts."""
        reversed_credits = TrackFactory.build(name="Neon Harbor", artists=["Another Band", "The Fictional Band"])
        other_artist = TrackFactory.build(name="Neon Harbor", artists=["Nova"])
        other_title = TrackFactory.build(name="Neon Harbor Nights", artists=["The Fictional Band"])
        kept_db = [
            await UserTrackModelFactory.create_async(user_id=user.id, fingerprint=track.fingerprint)
            for track in (reversed_credits, other_artist)
        ]
        await UserTrackModelFactory.create_async(user_id=user.id, fingerprint=other_title.fingerprint)
        other_user_db = await UserModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=other_user_db.id, track_id=kept_db[0].track_id)

        result = await track_repository.get_list(user.id, titles=["neon harbor", "unknown"])

        assert {t.id for t in result} == {user_track_db.id for user_track_db in kept_db}

    async def test__get_list__titles__empty(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id)

        result = await track_repository.get_list(user.id, titles=[])

        assert result == []

    async def test__get_list__exclude_rating_skipped(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        not_rating_skipped_db = await UserTrackModelFactory.create_async(
            user_id=user.id, score=None, rating_skipped=False
        )
        await UserTrackModelFactory.create_async(user_id=user.id, score=None, rating_skipped=True)

        result = await track_repository.get_list(user.id, exclude_rating_skipped=True)

        assert [t.id for t in result] == [not_rating_skipped_db.id]

    async def test__get_list__rating_skipped_only(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, score=None, rating_skipped=False)
        rating_skipped_db = await UserTrackModelFactory.create_async(user_id=user.id, score=None, rating_skipped=True)

        result = await track_repository.get_list(user.id, rating_skipped_only=True)

        assert [t.id for t in result] == [rating_skipped_db.id]

    @pytest.mark.parametrize("order_by", [o for o in TrackOrderBy if o != TrackOrderBy.RANDOM and not o.nullable])
    @pytest.mark.parametrize("sort_order", list(SortOrder))
    async def test__get_list__ordering(
        self,
        user: User,
        order_by: TrackOrderBy,
        sort_order: SortOrder,
        tracks_other: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        # Play counts in another order than the creation, so each ordering gives a different list
        played_counts = [2, 5, 1]
        tracks: list[UserTrackModel] = []

        for played_count in played_counts:
            tracks.append(await UserTrackModelFactory.create_async(user_id=user.id, played_count=played_count))
            await asyncio.sleep(0.01)

        def played_count_of(track: UserTrackModel) -> int:
            return played_counts[tracks.index(track)]

        key_func: Callable[[UserTrackModel], object]

        match order_by:
            case TrackOrderBy.CREATED_AT:
                key_func = operator.attrgetter("created_at")
            case TrackOrderBy.UPDATED_AT:
                key_func = operator.attrgetter("updated_at")
            case TrackOrderBy.PLAYED_COUNT:
                key_func = played_count_of
            case _:
                pytest.fail(f"Unhandled sort key: {order_by}")
                return

        expected_tracks = sorted(tracks, key=key_func, reverse=(sort_order == SortOrder.DESC))

        track_list = await track_repository.get_list(user.id, order=[(order_by, sort_order)])

        assert len(track_list) == len(expected_tracks)
        assert [t.id for t in track_list] == [t.id for t in expected_tracks]

    async def test__get_list__ordering__random(
        self,
        user: User,
        tracks_other: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        tracks = await UserTrackModelFactory.create_batch_async(size=10, user_id=user.id)
        track_ids = {t.id for t in tracks}

        random_list_1 = await track_repository.get_list(user.id, order=[(TrackOrderBy.RANDOM, SortOrder.ASC)])
        random_list_2 = await track_repository.get_list(user.id, order=[(TrackOrderBy.RANDOM, SortOrder.ASC)])

        assert len(random_list_1) == len(random_list_2) == 10
        assert {t.id for t in random_list_1} == {t.id for t in random_list_2} == track_ids

        # There is a "tiny chance" (1 in 10! ~= 1 in 3.6 million) this fails... If it happens, I will be a millionaire!
        assert [t.id for t in random_list_1] != [t.id for t in random_list_2]

    async def test__get_list__ordering__nullable(
        self,
        user: User,
        tracks_other: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        t1 = await UserTrackModelFactory.create_async(user_id=user.id, played_at_last=datetime(2023, 1, 1, tzinfo=UTC))
        t2 = await UserTrackModelFactory.create_async(user_id=user.id, played_at_last=datetime(2023, 6, 1, tzinfo=UTC))
        t3 = await UserTrackModelFactory.create_async(user_id=user.id, played_at_last=datetime(2024, 1, 1, tzinfo=UTC))
        t4 = await UserTrackModelFactory.create_async(user_id=user.id, played_at_last=None)

        tracks_asc = await track_repository.get_list(user.id, order=[(TrackOrderBy.PLAYED_AT_LAST, SortOrder.ASC)])
        assert [t.id for t in tracks_asc] == [t1.id, t2.id, t3.id, t4.id]

        tracks_desc = await track_repository.get_list(user.id, order=[(TrackOrderBy.PLAYED_AT_LAST, SortOrder.DESC)])
        assert [t.id for t in tracks_desc] == [t3.id, t2.id, t1.id, t4.id]

    @pytest.mark.parametrize(("offset", "limit"), [(None, None), (2, 5)])
    async def test__get_list__pagination(
        self,
        user: User,
        offset: int | None,
        limit: int | None,
        tracks: list[UserTrack],
        tracks_other: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        tracks_expected = tracks[offset : offset + limit] if offset is not None and limit is not None else tracks

        track_list = await track_repository.get_list(user.id, offset=offset, limit=limit)

        assert len(track_list) == len(tracks_expected)
        assert set([t.track.provider_links[0].provider_id for t in track_list]).issubset(
            [t.track.provider_links[0].provider_id for t in tracks]
        )
        assert sorted([t.track.provider_links[0].provider_id for t in track_list]) == sorted(
            [t.track.provider_links[0].provider_id for t in tracks_expected]
        )
        assert set([t.user_id for t in track_list]) == {user.id}

    async def test__count__nominal(self, user: User, track_repository: TrackRepository) -> None:
        await UserTrackModelFactory.create_batch_async(size=2, user_id=user.id)
        other_user_db = await UserModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=other_user_db.id)

        count = await track_repository.count(user_id=user.id)

        assert count == 2

    async def test__count__filtering(self, user: User, track_repository: TrackRepository) -> None:
        await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.HISTORY), score=None, rating_skipped=False, artists=["Nina Vale"]
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.HISTORY), score=None, rating_skipped=True, artists=["Nina Vale"]
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.HISTORY), score=7, rating_skipped=False, artists=["Nina Vale"]
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.HISTORY), score=None, rating_skipped=False, artists=["Otto Brune"]
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.DISCOVERY), score=None, rating_skipped=False, artists=["Nina Vale"]
        )

        count = await track_repository.count(
            user_id=user.id,
            source=TrackSource.HISTORY,
            unrated_only=True,
            exclude_rating_skipped=True,
            artist_name="nina vale",
        )

        assert count == 1

    async def test__search__sorted_by_name_then_id(self, user: User, track_repository: TrackRepository) -> None:
        karma_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Karma Police")
        creep_dbs = [await UserTrackModelFactory.create_async(user_id=user.id, name="Creep") for _ in range(2)]
        await UserTrackModelFactory.create_async(name="Airbag")

        tracks = await track_repository.search(user.id)

        assert [track.id for track in tracks] == [*sorted(t.id for t in creep_dbs), karma_db.id]

    async def test__search__artist__part_of_primary_ignoring_case(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        radiohead_db = await UserTrackModelFactory.create_async(user_id=user.id, artists=["Radiohead", "Other Artist"])
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Other Artist", "Radiohead"])

        tracks = await track_repository.search(user.id, artist="DIOHE")

        assert [track.id for track in tracks] == [radiohead_db.id]

    async def test__search__name__part_ignoring_case(self, user: User, track_repository: TrackRepository) -> None:
        karma_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Karma Police")
        await UserTrackModelFactory.create_async(user_id=user.id, name="Creep")

        tracks = await track_repository.search(user.id, name="police")

        assert [track.id for track in tracks] == [karma_db.id]

    async def test__search__name__wildcard_escaped(self, user: User, track_repository: TrackRepository) -> None:
        percent_db = await UserTrackModelFactory.create_async(user_id=user.id, name="100% Pure Love")
        await UserTrackModelFactory.create_async(user_id=user.id, name="100 Pure Love")

        tracks = await track_repository.search(user.id, name="100%")

        assert [track.id for track in tracks] == [percent_db.id]

    async def test__search__provider_and_source(self, user: User, track_repository: TrackRepository) -> None:
        linked_db = await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY)
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY, provider_links=[])
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.DISCOVERY)

        tracks = await track_repository.search(user.id, provider=MusicProvider.SPOTIFY, source=TrackSource.HISTORY)

        assert [track.id for track in tracks] == [linked_db.id]

    async def test__search__track_id(self, user: User, track_repository: TrackRepository) -> None:
        creep_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Creep")
        await UserTrackModelFactory.create_async(user_id=user.id, name="Karma Police")

        tracks = await track_repository.search(user.id, user_track_id=creep_db.id)

        assert [track.id for track in tracks] == [creep_db.id]

    async def test__search__track_id__other_user(self, user: User, track_repository: TrackRepository) -> None:
        other_user_db = await UserModelFactory.create_async()
        other_track_db = await UserTrackModelFactory.create_async(user_id=other_user_db.id)

        tracks = await track_repository.search(user.id, user_track_id=other_track_db.id)

        assert tracks == []

    async def test__search__after_and_limit(self, user: User, track_repository: TrackRepository) -> None:
        airbag_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Airbag")
        creep_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Creep")
        await UserTrackModelFactory.create_async(user_id=user.id, name="Karma Police")

        tracks = await track_repository.search(user.id, after=TrackPageKey(name="Airbag", id=airbag_db.id), limit=1)

        assert [track.id for track in tracks] == [creep_db.id]

    async def test__get_known_identifiers__none(self, user: User, track_repository: TrackRepository) -> None:
        known_identifiers = await track_repository.get_known_identifiers(
            user_id=user.id,
            fingerprints=[],
        )
        assert not known_identifiers.fingerprints

    async def test__get_known_identifiers__fingerprint(self, user: User, track_repository: TrackRepository) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, fingerprint="foo")
        bar_db = await UserTrackModelFactory.create_async(user_id=user.id, fingerprint="bar")
        await UserTrackModelFactory.create_async(user_id=user.id, fingerprint="baz")
        # Another user, with a track in common and one of their own
        other_db = await UserTrackModelFactory.create_async(track_id=bar_db.track_id)
        await UserTrackModelFactory.create_async(user_id=other_db.user_id, fingerprint="qux")

        known_identifiers = await track_repository.get_known_identifiers(
            user_id=user.id,
            fingerprints=["foo", "bar", "qux"],
        )

        assert known_identifiers.fingerprints == frozenset(["foo", "bar"])

    async def test__get_covered_artists__nominal(self, user: User, track_repository: TrackRepository) -> None:
        """Counted on the primary artist, most tracks first, ties by name, capped; other users' tracks ignored."""
        for artist, tracks_count in [
            ("Tied Band", 2),
            ("The Fictional Band", 3),
            ("Another Band", 2),
            ("Lone Band", 1),
        ]:
            for _ in range(tracks_count):
                await UserTrackModelFactory.create_async(user_id=user.id, artists=[artist, "A Featured Artist"])

        for _ in range(4):
            await UserTrackModelFactory.create_async(artists=["Lone Band"])  # Another user

        covered_artists = await track_repository.get_covered_artists(user_id=user.id, limit=3)

        assert list(covered_artists.items()) == [("The Fictional Band", 3), ("Another Band", 2), ("Tied Band", 2)]

    async def test__get_artist_stats__nominal(self, user: User, track_repository: TrackRepository) -> None:
        """Grouped on the primary artist; unrated tracks count in the tracks and plays only; other users ignored."""
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Band A", "A Featured Artist"], score=8)
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Band A"], score=6, played_count=3)
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Band A"], score=None, played_count=2)
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Band B"], score=None)
        await UserTrackModelFactory.create_async(artists=["Band A"], score=10, played_count=5)  # Another user

        all_stats = await track_repository.get_artist_stats(user_id=user.id)

        assert sorted(all_stats, key=operator.attrgetter("artist")) == [
            ArtistStats(artist="Band A", track_count=3, plays_count=5, rated_count=2, rated_sum=14),
            ArtistStats(artist="Band B", track_count=1, plays_count=0, rated_count=0, rated_sum=0),
        ]

    async def test__get_artist_stats__score_range(self, user: User, track_repository: TrackRepository) -> None:
        """Out-of-range scores leave the ratings, not the track count."""
        for score in (2, 5, 7, 9):
            await UserTrackModelFactory.create_async(user_id=user.id, artists=["Band A"], score=score)

        all_stats = await track_repository.get_artist_stats(user_id=user.id, score_min=5, score_max=7)

        assert all_stats == [ArtistStats(artist="Band A", track_count=4, plays_count=0, rated_count=2, rated_sum=12)]

    async def test__get_artist_stats__source(self, user: User, track_repository: TrackRepository) -> None:
        await UserTrackModelFactory.create_async(
            user_id=user.id, artists=["Band A"], score=8, source=TrackSource.HISTORY
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id,
            artists=["Band A"],
            score=4,
            source=TrackSource.HISTORY | TrackSource.DISCOVERY,
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, artists=["Band B"], score=6, source=TrackSource.DISCOVERY
        )

        all_stats = await track_repository.get_artist_stats(user_id=user.id, source=TrackSource.HISTORY)

        assert all_stats == [ArtistStats(artist="Band A", track_count=2, plays_count=0, rated_count=2, rated_sum=12)]

    async def test__get_tag_stats__nominal(self, user: User, track_repository: TrackRepository) -> None:
        """A track counts in each of its genres, every tier; untagged tracks and other users ignored."""
        await UserTrackModelFactory.create_async(
            user_id=user.id, genres=["rock", "post-rock"], score=8, played_count=2
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, genres=["rock", "indie-rock"], score=None, played_count=1
        )
        await UserTrackModelFactory.create_async(user_id=user.id, genres=[], score=10)
        await UserTrackModelFactory.create_async(genres=["rock"], score=2)  # Another user

        all_stats = await track_repository.get_tag_stats(user_id=user.id, field=EnrichField.GENRE)

        assert sorted(all_stats, key=operator.attrgetter("tag")) == [
            TagStats(tag="indie-rock", track_count=1, plays_count=1, rated_count=0, rated_sum=0),
            TagStats(tag="post-rock", track_count=1, plays_count=2, rated_count=1, rated_sum=8),
            TagStats(tag="rock", track_count=2, plays_count=3, rated_count=1, rated_sum=8),
        ]

    async def test__get_tag_stats__tier(self, user: User, track_repository: TrackRepository) -> None:
        """The genre at the tier's position only; a track without that tier is skipped."""
        await UserTrackModelFactory.create_async(user_id=user.id, genres=["rock", "post-rock", "math-rock"], score=6)
        await UserTrackModelFactory.create_async(user_id=user.id, genres=["rock", "indie-rock"], score=8)

        all_stats = await track_repository.get_tag_stats(
            user_id=user.id, field=EnrichField.GENRE, tier=GenreTier.MICRO
        )

        assert all_stats == [TagStats(tag="math-rock", track_count=1, plays_count=0, rated_count=1, rated_sum=6)]

    async def test__get_tag_stats__tier__not_genre(self, user: User, track_repository: TrackRepository) -> None:
        with pytest.raises(ValueError, match="A genre tier only applies to genres"):
            await track_repository.get_tag_stats(user_id=user.id, field=EnrichField.MOOD, tier=GenreTier.MACRO)

    async def test__get_tag_stats__duplicate_tag(self, user: User, track_repository: TrackRepository) -> None:
        """A tag listed twice on a track counts the track once."""
        await UserTrackModelFactory.create_async(user_id=user.id, moods=["chill", "chill"], score=7, played_count=1)

        all_stats = await track_repository.get_tag_stats(user_id=user.id, field=EnrichField.MOOD)

        assert all_stats == [TagStats(tag="chill", track_count=1, plays_count=1, rated_count=1, rated_sum=7)]

    async def test__get_tag_stats__filters(self, user: User, track_repository: TrackRepository) -> None:
        """NULL locales are skipped; the source filters tracks, the score range only the ratings."""
        for score in (2, 6, 9):
            await UserTrackModelFactory.create_async(
                user_id=user.id, locales=["fr"], score=score, source=TrackSource.HISTORY
            )

        await UserTrackModelFactory.create_async(user_id=user.id, locales=None, score=6, source=TrackSource.HISTORY)
        await UserTrackModelFactory.create_async(
            user_id=user.id, locales=["fr"], score=6, source=TrackSource.DISCOVERY
        )

        all_stats = await track_repository.get_tag_stats(
            user_id=user.id,
            field=EnrichField.LOCALE,
            source=TrackSource.HISTORY,
            score_min=5,
            score_max=8,
        )

        assert all_stats == [TagStats(tag="fr", track_count=3, plays_count=0, rated_count=1, rated_sum=6)]

    @pytest.mark.parametrize(
        ("field", "unenriched_count"),
        [
            pytest.param(EnrichField.GENRE, 1, id="genre"),
            pytest.param(EnrichField.MOOD, 2, id="mood"),
            pytest.param(EnrichField.LOCALE, 1, id="locale"),
        ],
    )
    async def test__get_library_stats__nominal(
        self,
        user: User,
        track_repository: TrackRepository,
        field: EnrichField,
        unenriched_count: int,
    ) -> None:
        """Every track of the source counts; an empty locale list is enriched (no lyrics), a NULL one is not."""
        history = TrackSource.HISTORY
        await UserTrackModelFactory.create_async(
            user_id=user.id, genres=["rock"], moods=["chill"], locales=[], score=4, source=history
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, genres=["rock"], moods=[], locales=["fr"], score=8, source=history
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, genres=[], moods=[], locales=None, score=9, source=history
        )
        await UserTrackModelFactory.create_async(user_id=user.id, genres=[], source=TrackSource.DISCOVERY, score=1)
        await UserTrackModelFactory.create_async(genres=[], score=1)  # Another user

        library_stats = await track_repository.get_library_stats(
            user_id=user.id,
            field=field,
            source=TrackSource.HISTORY,
            score_max=8,
        )

        assert library_stats == LibraryStats(
            track_count=3,
            rated_count=2,
            rated_sum=12,
            unenriched_count=unenriched_count,
        )

    async def test__bulk_upsert__create(
        self,
        user: User,
        tracks_create: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        tracks_saved, create_count = await track_repository.bulk_upsert(
            tracks_create,
            batch_size=int(len(tracks_create) / 5),
        )

        assert create_count == 10
        assert tracks_saved == {t.track.fingerprint: t for t in tracks_create}
        tracks_loaded = await track_repository.get_list(user_id=user.id)
        assert {t.track.fingerprint: t for t in tracks_loaded} == tracks_saved

    async def test__bulk_upsert__known__keeps_the_first_write(
        self,
        user: User,
        tracks: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        renamed = [
            dataclasses.replace(
                t, track=dataclasses.replace(t.track, name="Other", artists=["Other"], album_name="Other")
            )
            for t in tracks
        ]

        _, create_count = await track_repository.bulk_upsert(renamed, batch_size=3)

        assert create_count == 0
        tracks_loaded = await track_repository.get_list(user_id=user.id)
        assert {t.id: t for t in tracks_loaded} == {t.id: t for t in tracks}

    async def test__bulk_upsert__conflict__returns_existing_ids(
        self,
        tracks: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        existing = tracks[0]
        # Same user and fingerprint, but new entity IDs: the row already in the DB wins.
        tracks_saved, create_count = await track_repository.bulk_upsert(
            [
                dataclasses.replace(
                    existing, id=uuid.uuid4(), track=dataclasses.replace(existing.track, id=uuid.uuid4())
                )
            ],
            batch_size=10,
        )

        user_track = tracks_saved[existing.track.fingerprint]
        assert (user_track.id, user_track.track.id) == (existing.id, existing.track.id)
        assert create_count == 0

    async def test__bulk_upsert__shared_track(
        self,
        user: User,
        async_session_db: AsyncSession,
        track_repository: TrackRepository,
    ) -> None:
        other = await UserTrackModelFactory.create_entity_async(
            name="Creep", artists=["Radiohead"], album_name="Pablo Honey", genres=["rock"], score=9, played_count=2
        )
        link = ProviderLink(provider=MusicProvider.SPOTIFY, provider_id="single-id")
        user_track = UserTrackFactory.build(
            user_id=user.id,
            track=TrackFactory.build(
                name="CREEP", artists=["RADIOHEAD"], fingerprint=other.track.fingerprint, provider_links=[link]
            ),
        )

        tracks_saved, create_count = await track_repository.bulk_upsert([user_track], batch_size=10)

        # New to the user, though not to the catalog
        assert create_count == 1
        saved = tracks_saved[other.track.fingerprint]
        assert (saved.id, saved.track.id) == (user_track.id, other.track.id)
        assert (await async_session_db.execute(select(func.count()).select_from(TrackModel))).scalar_one() == 1

        # One song for both, as first written, with the links of both
        track = dataclasses.replace(other.track, provider_links=[*other.track.provider_links, link])
        assert await track_repository.get_list(user.id) == [dataclasses.replace(user_track, track=track)]
        assert await track_repository.get_list(other.user_id) == [dataclasses.replace(other, track=track)]

    async def test__bulk_upsert__both(
        self,
        user: User,
        tracks: list[UserTrack],
        tracks_create: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        tracks_mix = [*tracks_create[:5], *tracks[:5]]

        tracks_saved, create_count = await track_repository.bulk_upsert(tracks_mix, batch_size=300)

        assert create_count == 5
        assert tracks_saved == {t.track.fingerprint: t for t in tracks_mix}

    async def test__bulk_upsert__play_data__computed_from_the_plays(
        self,
        user: User,
        track_repository: TrackRepository,
        track_play_repository: TrackPlayRepository,
    ) -> None:
        user_track = UserTrackFactory.build(
            user_id=user.id, played_count=7, played_at_last=datetime(2023, 1, 1, tzinfo=UTC)
        )
        tracks_saved, _ = await track_repository.bulk_upsert([user_track], batch_size=1)
        first, last = datetime(2024, 1, 1, tzinfo=UTC), datetime(2024, 6, 1, tzinfo=UTC)
        await track_play_repository.bulk_create(
            [
                TrackPlay(user_track_id=tracks_saved[user_track.track.fingerprint].id, played_at=moment)
                for moment in (first, last)
            ]
        )

        [track_loaded] = await track_repository.get_list(user_id=user.id)

        # The values the entity carried are never written: only its plays count.
        assert (track_loaded.played_count, track_loaded.played_at_first, track_loaded.played_at_last) == (
            2,
            first,
            last,
        )

    async def test__bulk_upsert__same_fingerprint_different_provider_id__merges_links(
        self,
        user: User,
        track_repository: TrackRepository,
        async_session_db: AsyncSession,
    ) -> None:
        """The same song under two Spotify IDs (single, album) across imports is one row holding both links, once each,
        in the order they came."""
        single = TrackFactory.build(
            provider_links=[ProviderLink(provider=MusicProvider.SPOTIFY, provider_id="single_version")],
        )
        album = dataclasses.replace(
            single,
            provider_links=[ProviderLink(provider=MusicProvider.SPOTIFY, provider_id="album_version")],
        )
        first = UserTrackFactory.build(user_id=user.id, track=single)
        second = dataclasses.replace(first, track=album)

        _, created_first = await track_repository.bulk_upsert([first], batch_size=10)
        _, created_second = await track_repository.bulk_upsert([second], batch_size=10)
        _, created_again = await track_repository.bulk_upsert([first], batch_size=10)

        assert (created_first, created_second, created_again) == (1, 0, 0)

        stmt = select(TrackModel).where(TrackModel.fingerprint == single.fingerprint)
        rows = (await async_session_db.execute(stmt)).scalars().all()
        assert len(rows) == 1
        assert rows[0].provider_links == [
            {"provider": MusicProvider.SPOTIFY.value, "provider_id": "single_version"},
            {"provider": MusicProvider.SPOTIFY.value, "provider_id": "album_version"},
        ]

    async def test__bulk_upsert__too_many_links__first_ones_kept(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        links = [
            ProviderLink(provider=MusicProvider.SPOTIFY, provider_id=f"id-{rank}")
            for rank in range(TRACK_PROVIDER_LINKS_MAX + 1)
        ]
        first = UserTrackFactory.build(user_id=user.id, track=TrackFactory.build(provider_links=links[:-2]))
        second = dataclasses.replace(first, track=dataclasses.replace(first.track, provider_links=links[-2:]))

        await track_repository.bulk_upsert([first], batch_size=1)
        await track_repository.bulk_upsert([second], batch_size=1)
        await track_repository.bulk_upsert([second], batch_size=1)

        [user_track] = await track_repository.get_list(user.id)
        assert user_track.track.provider_links == links[:TRACK_PROVIDER_LINKS_MAX]

    async def test__bulk_upsert__long_name(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        name = "𝔞" * TRACK_NAME_MAX_LENGTH  # 4 bytes in UTF-8, the most a character takes
        user_track = UserTrackFactory.build(user_id=user.id, track=TrackFactory.build(name=name, album_name=name))

        await track_repository.bulk_upsert([user_track], batch_size=1)

        stmt = select(TrackModel).where(TrackModel.id == user_track.track.id)
        track_db = (await async_session_db.execute(stmt)).scalar_one()
        assert (track_db.name, track_db.album_name) == (name, name)

    async def test__bulk_upsert__does_not_overwrite_rating_skipped(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        user_track = UserTrackFactory.build(user_id=user.id, rating_skipped=False)
        await track_repository.bulk_upsert([user_track], batch_size=1)

        await track_repository.skip_rating(user_id=user.id, user_track_id=user_track.id)

        track_not_rating_skipped = dataclasses.replace(user_track, rating_skipped=False)
        await track_repository.bulk_upsert([track_not_rating_skipped], batch_size=1)

        stmt = select(UserTrackModel).where(UserTrackModel.id == user_track.id)
        user_track_db = (await async_session_db.execute(stmt)).scalar_one()
        assert user_track_db.rating_skipped is True

    async def test__rate__updates_score_and_clears_rating_skip(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id, score=None, rating_skipped=True)

        await track_repository.rate(user_id=user.id, user_track_id=user_track_db.id, score=7)

        stmt = select(UserTrackModel).where(UserTrackModel.id == user_track_db.id)
        updated = (await async_session_db.execute(stmt)).scalar_one()
        assert (updated.score, updated.rating_skipped) == (7, False)

    async def test__shared_track__rate_skip_rating_delete__other_listener_untouched(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        other = await UserTrackModelFactory.create_entity_async(score=3, rating_skipped=False, played_count=2)
        user_track_db = await UserTrackModelFactory.create_async(
            user_id=user.id, track_id=other.track.id, score=None, played_count=1
        )

        await track_repository.rate(user_id=user.id, user_track_id=user_track_db.id, score=9)
        await track_repository.skip_rating(user_id=user.id, user_track_id=user_track_db.id)
        await track_repository.delete(user_id=user.id, user_track_ids=[user_track_db.id])

        assert await track_repository.get_list(user.id) == []
        assert await track_repository.get_list(other.user_id) == [other]

    async def test__purge__shared_track__other_listener_untouched(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        other = await UserTrackModelFactory.create_entity_async(played_count=2)
        await UserTrackModelFactory.create_async(user_id=user.id, track_id=other.track.id)

        count = await track_repository.purge(user_id=user.id, provider=MusicProvider.SPOTIFY)

        assert count == 1
        assert await track_repository.get_list(other.user_id) == [other]

    async def test__rate__raises_when_track_not_found(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        with pytest.raises(TrackNotFoundError):
            await track_repository.rate(user_id=user.id, user_track_id=uuid.uuid4(), score=5)

    async def test__rate__raises_when_wrong_user(
        self,
        track_repository: TrackRepository,
    ) -> None:
        other_user_db = await UserModelFactory.create_async()
        user_track_db = await UserTrackModelFactory.create_async(user_id=other_user_db.id)

        with pytest.raises(TrackNotFoundError):
            await track_repository.rate(user_id=uuid.uuid4(), user_track_id=user_track_db.id, score=5)

    async def test__reset_score__clears_rated_and_skipped_of_the_source(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        history_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.HISTORY), score=8
        )
        rating_skipped_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.HISTORY), score=None, rating_skipped=True
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.HISTORY), score=None, rating_skipped=False
        )
        discovery_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.DISCOVERY), score=6
        )

        count = await track_repository.reset_score(user_id=user.id, source=TrackSource.HISTORY)
        assert count == 2

        stmt = select(UserTrackModel).where(UserTrackModel.id == history_db.id)
        history_updated = (await async_session_db.execute(stmt)).scalar_one()
        assert history_updated.score is None

        stmt = select(UserTrackModel).where(UserTrackModel.id == rating_skipped_db.id)
        skipped_updated = (await async_session_db.execute(stmt)).scalar_one()
        assert skipped_updated.rating_skipped is False

        stmt = select(UserTrackModel).where(UserTrackModel.id == discovery_db.id)
        discovery_updated = (await async_session_db.execute(stmt)).scalar_one()
        assert discovery_updated.score == 6

    async def test__reset_score__every_source(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        history_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.HISTORY), score=8
        )
        discovery_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=int(TrackSource.DISCOVERY), score=None, rating_skipped=True
        )

        count = await track_repository.reset_score(user_id=user.id, source=None)

        assert count == 2

        stmt = select(UserTrackModel).where(UserTrackModel.id == history_db.id)
        assert (await async_session_db.execute(stmt)).scalar_one().score is None

        stmt = select(UserTrackModel).where(UserTrackModel.id == discovery_db.id)
        assert (await async_session_db.execute(stmt)).scalar_one().rating_skipped is False

    async def test__reset_score__scoped_to_user(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        own_db = await UserTrackModelFactory.create_async(user_id=user.id, source=int(TrackSource.HISTORY), score=8)
        other_user_db = await UserModelFactory.create_async()
        other_db = await UserTrackModelFactory.create_async(
            user_id=other_user_db.id, source=int(TrackSource.HISTORY), score=5
        )

        count = await track_repository.reset_score(user_id=user.id, source=TrackSource.HISTORY)
        assert count == 1

        stmt = select(UserTrackModel).where(UserTrackModel.id == own_db.id)
        assert (await async_session_db.execute(stmt)).scalar_one().score is None

        stmt = select(UserTrackModel).where(UserTrackModel.id == other_db.id)
        assert (await async_session_db.execute(stmt)).scalar_one().score == 5

    async def test__delete__by_ids(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        target = await UserTrackModelFactory.create_async(user_id=user.id)
        other = await UserTrackModelFactory.create_async(user_id=user.id)

        count = await track_repository.delete(user_id=user.id, user_track_ids=[target.id])

        assert count == 1
        assert (
            await async_session_db.execute(select(UserTrackModel).where(UserTrackModel.id == target.id))
        ).scalar_one_or_none() is None
        assert (
            await async_session_db.execute(select(UserTrackModel).where(UserTrackModel.id == other.id))
        ).scalar_one_or_none() is not None

    async def test__delete__more_ids_than_bind_params(self, user: User, track_repository: TrackRepository) -> None:
        # asyncpg caps a query at 32767 bind parameters: a whole library must fit in one.
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)
        user_track_ids = [user_track_db.id, *(uuid.uuid4() for _ in range(40_000))]

        count = await track_repository.delete(user_id=user.id, user_track_ids=user_track_ids)

        assert count == 1

    async def test__delete__scoped_to_user(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        other_user_db = await UserModelFactory.create_async()
        other_track = await UserTrackModelFactory.create_async(user_id=other_user_db.id)

        count = await track_repository.delete(user_id=user.id, user_track_ids=[other_track.id])

        assert count == 0
        assert (
            await async_session_db.execute(select(UserTrackModel).where(UserTrackModel.id == other_track.id))
        ).scalar_one_or_none() is not None

    async def test__purge(
        self,
        async_session_db: AsyncSession,
        user: User,
        tracks: list[UserTrack],
        tracks_other: list[UserTrack],
        track_repository: TrackRepository,
    ) -> None:
        count = await track_repository.purge(user_id=user.id)

        assert count == len(tracks)
        stmt = select(func.count()).select_from(UserTrackModel).where(UserTrackModel.user_id == user.id)
        assert (await async_session_db.execute(stmt)).scalar() == 0
        stmt = select(func.count()).select_from(UserTrackModel).where(UserTrackModel.user_id != user.id)
        assert (await async_session_db.execute(stmt)).scalar() == len(tracks_other)

    async def test__delete__provider(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        spotify_db = await UserTrackModelFactory.create_async(user_id=user.id)
        # No second provider exists yet: a raw link stands for one
        other_db = await UserTrackModelFactory.create_async(
            user_id=user.id, provider_links=[{"provider": "other", "provider_id": "other-id"}]
        )

        count = await track_repository.delete(
            user_id=user.id,
            user_track_ids=[spotify_db.id, other_db.id],
            provider=MusicProvider.SPOTIFY,
        )

        assert count == 1
        assert (await async_session_db.execute(select(UserTrackModel.id))).scalars().all() == [other_db.id]

    async def test__purge__provider(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        await UserTrackModelFactory.create_batch_async(size=2, user_id=user.id)
        other_db = await UserTrackModelFactory.create_async(
            user_id=user.id, provider_links=[{"provider": "other", "provider_id": "other-id"}]
        )
        other_user_track_db = await UserTrackModelFactory.create_async()

        count = await track_repository.purge(user_id=user.id, provider=MusicProvider.SPOTIFY)

        assert count == 2
        remaining_ids = set((await async_session_db.execute(select(UserTrackModel.id))).scalars())
        assert remaining_ids == {other_db.id, other_user_track_db.id}

    async def test__skip_rating__marks_rating_skipped(
        self,
        async_session_db: AsyncSession,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id, rating_skipped=False)

        await track_repository.skip_rating(user_id=user.id, user_track_id=user_track_db.id)

        stmt = select(UserTrackModel).where(UserTrackModel.id == user_track_db.id)
        updated = (await async_session_db.execute(stmt)).scalar_one()
        assert updated.rating_skipped is True

    async def test__skip_rating__raises_when_track_not_found(
        self,
        user: User,
        track_repository: TrackRepository,
    ) -> None:
        with pytest.raises(TrackNotFoundError):
            await track_repository.skip_rating(user_id=user.id, user_track_id=uuid.uuid4())

    async def test__skip_rating__raises_when_wrong_user(
        self,
        track_repository: TrackRepository,
    ) -> None:
        other_user_db = await UserModelFactory.create_async()
        user_track_db = await UserTrackModelFactory.create_async(user_id=other_user_db.id)

        with pytest.raises(TrackNotFoundError):
            await track_repository.skip_rating(user_id=uuid.uuid4(), user_track_id=user_track_db.id)

    @pytest.mark.parametrize(
        ("tags", "expected_tags"),
        [
            pytest.param(
                {"genres": [GenreTag.FOLK], "moods": [MoodTag.CHILL], "locales": ["fr"]},
                (["folk"], ["chill"], ["fr"]),
                id="replaced",
            ),
            pytest.param({"genres": [], "moods": [], "locales": None}, (["rock"], ["energetic"], ["en"]), id="kept"),
            # No sung language is an answer, unlike no genre
            pytest.param({"genres": [], "moods": [], "locales": []}, (["rock"], ["energetic"], []), id="instrumental"),
        ],
    )
    async def test__bulk_update__never_emptied(
        self,
        async_session_db: AsyncSession,
        track_repository: TrackRepository,
        tags: dict[str, Any],
        expected_tags: tuple[list[str], list[str], list[str]],
    ) -> None:
        track_db = await TrackModelFactory.create_async(genres=["rock"], moods=["energetic"], locales=["en"])
        track = dataclasses.replace(track_db.to_entity(), **tags)

        await track_repository.bulk_update([track], fields=frozenset(EnrichField))

        stmt = select(TrackModel.genres, TrackModel.moods, TrackModel.locales).where(TrackModel.id == track_db.id)
        assert (await async_session_db.execute(stmt)).one() == expected_tags


class TestTrackSQLRepositoryConcurrency:
    """Two transactions writing the same tracks of the catalog, given in opposite orders."""

    @pytest.fixture
    async def tracks(self, async_session_trans: AsyncSession) -> list[UserTrack]:
        """Two tracks of the catalog, in fingerprint order, each in the library of both users: first one's, then the
        other's."""
        users_db = [await UserModelFactory.create_async() for _ in range(2)]
        tracks_db = [await TrackModelFactory.create_async(fingerprint=fingerprint) for fingerprint in ("a", "b")]
        tracks = [
            await UserTrackModelFactory.create_entity_async(user_id=user_db.id, track_id=track_db.id)
            for user_db in users_db
            for track_db in tracks_db
        ]
        await async_session_trans.commit()
        return tracks

    async def test__bulk_upsert__opposite_orders__no_deadlock(
        self,
        tracks: list[UserTrack],
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        first_a, first_b, second_a, second_b = tracks

        async with async_session_factory() as first_session, async_session_factory() as second_session:
            await TrackSQLRepository(first_session).bulk_upsert([first_a], batch_size=1)
            second = asyncio.create_task(
                TrackSQLRepository(second_session).bulk_upsert([second_b, second_a], batch_size=1)
            )
            await self._wait_until_blocking(first_session)

            # The second one waits for `a` without holding `b`: the first one can go on
            await TrackSQLRepository(first_session).bulk_upsert([first_b], batch_size=1)
            await first_session.commit()
            tracks_saved, _ = await second

        assert tracks_saved.keys() == {"a", "b"}

    async def test__bulk_update__opposite_orders__no_deadlock(
        self,
        tracks: list[UserTrack],
        async_session_trans: AsyncSession,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        first_a, first_b, *_ = tracks
        enriched = [dataclasses.replace(t.track, genres=[GenreTag.ROCK]) for t in (first_b, first_a)]

        async with async_session_factory() as first_session, async_session_factory() as second_session:
            await TrackSQLRepository(first_session).bulk_upsert([first_a], batch_size=1)
            second = asyncio.create_task(
                TrackSQLRepository(second_session).bulk_update(enriched, fields=frozenset({EnrichField.GENRE}))
            )
            await self._wait_until_blocking(first_session)

            await TrackSQLRepository(first_session).bulk_upsert([first_b], batch_size=1)
            await first_session.commit()
            await second
            await second_session.commit()

        genres = (await async_session_trans.execute(select(TrackModel.genres))).scalars().all()
        assert genres == [["rock"], ["rock"]]

    async def test__claim_for_enrichment__held_by_an_open_transaction__skipped(
        self,
        tracks: list[UserTrack],
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        track_a, track_b = tracks[0].track, tracks[1].track
        until = datetime.now(UTC) + timedelta(days=1)

        async with async_session_factory() as first_session, async_session_factory() as second_session:
            await TrackSQLRepository(first_session).claim_for_enrichment([track_a.id], until=until)

            # Not committed yet: the second run takes what is left, without waiting
            async with asyncio.timeout(5):
                claimed = await TrackSQLRepository(second_session).claim_for_enrichment(
                    [track_a.id, track_b.id], until=until
                )
            await first_session.commit()

        assert [track.id for track in claimed] == [track_b.id]

    async def _wait_until_blocking(self, session: AsyncSession) -> None:
        """Waits until another transaction waits for a lock the session holds."""
        stmt = text(
            "SELECT EXISTS (SELECT 1 FROM pg_locks "
            "WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
        )

        async with asyncio.timeout(5):
            while not (await session.execute(stmt)).scalar_one():
                await asyncio.sleep(0.01)
