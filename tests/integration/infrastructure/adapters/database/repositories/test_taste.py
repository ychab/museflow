import asyncio
import uuid
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

from museflow.application.ports.repositories.taste import TasteProfileRepository
from museflow.domain.entities.user import User
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.value_objects.taste import TasteProfileCheckpoint
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.taste import TasteProfileModel
from museflow.infrastructure.adapters.database.repositories.taste import TasteProfileSQLRepository

from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.taste import TasteProfileDataFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.unit.factories.entities.taste import TasteProfileFactory
from tests.unit.factories.value_objects.taste import ListeningPeriodFactory


class TestTasteProfileSQLRepository:
    async def test__upsert__create(
        self,
        async_session_db: AsyncSession,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        profile = TasteProfileFactory.build(
            user_id=user.id,
            name="my-profile",
            tracks_count=100,
            logic_version="1.0",
        )

        result = await taste_profile_repository.upsert(profile)

        assert result.id == profile.id
        assert result.user_id == user.id
        assert result.tracks_count == 100
        assert result.logic_version == "1.0"

        stmt = select(func.count()).select_from(TasteProfileModel).where(TasteProfileModel.id == profile.id)
        count = (await async_session_db.execute(stmt)).scalar()
        assert count == 1

    async def test__upsert__update(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        profile_v1 = TasteProfileFactory.build(
            user_id=user.id,
            name="my-profile",
            tracks_count=10,
            logic_version="1.0",
        )
        profile_v1 = await taste_profile_repository.upsert(profile_v1)

        profile_v2 = TasteProfileFactory.build(
            user_id=user.id,
            name="my-profile",
            tracks_count=99,
            logic_version="2.0",
            rated_only=not profile_v1.rated_only,
        )
        assert profile_v2.id != profile_v1.id  # In the beginning, the ids are different

        profile_v2 = await taste_profile_repository.upsert(profile_v2)

        assert profile_v2.id == profile_v1.id  # then once merge, the original id is preserved
        assert profile_v2.tracks_count == 99
        assert profile_v2.rated_only is not profile_v1.rated_only
        assert profile_v2.logic_version == "2.0"

    async def test__get__found(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="my-profile")
        await TasteProfileModelFactory.create_async()  # Another user

        profile_get = await taste_profile_repository.get(user_id=user.id, name="my-profile")

        assert profile_get is not None
        assert profile_get.id == profile_db.id

    async def test__get__not_found(self, taste_profile_repository: TasteProfileRepository) -> None:
        result = await taste_profile_repository.get(user_id=uuid.uuid4(), name="my-profile")
        assert result is None

    async def test__get_list__paged(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        profiles_db = [await TasteProfileModelFactory.create_async(user_id=user.id) for _ in range(3)]
        await TasteProfileModelFactory.create_async()  # Another user

        result = await taste_profile_repository.get_list(user_id=user.id, limit=2, offset=1)

        # The last updated first: the page skips the latest one
        assert [profile.id for profile in result] == [profiles_db[1].id, profiles_db[0].id]

    async def test__count(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        for _ in range(2):
            await TasteProfileModelFactory.create_async(user_id=user.id)
        await TasteProfileModelFactory.create_async()  # Another user

        assert await taste_profile_repository.count(user_id=user.id) == 2

    async def test__get_default__found(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        default_db = await TasteProfileModelFactory.create_async(user_id=user.id, is_default=True)
        await TasteProfileModelFactory.create_async(user_id=user.id)  # Created later
        await TasteProfileModelFactory.create_async(is_default=True)  # Another user

        result = await taste_profile_repository.get_default(user_id=user.id)

        assert result is not None
        assert result.id == default_db.id
        assert result.is_default is True

    async def test__get_default__not_found(self, taste_profile_repository: TasteProfileRepository) -> None:
        result = await taste_profile_repository.get_default(user_id=uuid.uuid4())
        assert result is None

    async def test__set_default__nominal(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        profiles_db = [
            await TasteProfileModelFactory.create_async(user_id=user.id, name="summer", is_default=True),
            await TasteProfileModelFactory.create_async(user_id=user.id, name="winter"),
        ]
        other_db = await TasteProfileModelFactory.create_async(name="winter", is_default=True)  # Another user
        updated_dates = {profile_db.name: profile_db.updated_at for profile_db in profiles_db}

        assert await taste_profile_repository.set_default(user_id=user.id, name="winter") is True

        profiles = await taste_profile_repository.get_list(user_id=user.id)
        assert {profile.name: profile.is_default for profile in profiles} == {"summer": False, "winter": True}
        # The profiles were not built again: the lists sorted by this date keep their order
        assert {profile.name: profile.updated_at for profile in profiles} == updated_dates
        other_profile = await taste_profile_repository.get_default(user_id=other_db.user_id)
        assert other_profile is not None

    async def test__set_default__already(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="winter", is_default=True)

        assert await taste_profile_repository.set_default(user_id=user.id, name="winter") is True

        result = await taste_profile_repository.get_default(user_id=user.id)
        assert result is not None
        assert result.id == profile_db.id

    async def test__set_default__not_found(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        assert await taste_profile_repository.set_default(user_id=user.id, name="winter") is False

    async def test__upsert__default(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        await TasteProfileModelFactory.create_async(is_default=True)  # Another user

        # The flag of the entity is ignored, both ways
        first = await taste_profile_repository.upsert(
            TasteProfileFactory.build(user_id=user.id, name="first", is_default=False)
        )
        second = await taste_profile_repository.upsert(
            TasteProfileFactory.build(user_id=user.id, name="second", is_default=True)
        )
        assert (first.is_default, second.is_default) == (True, False)

        # Built again, each keeps its own
        first = await taste_profile_repository.upsert(
            TasteProfileFactory.build(user_id=user.id, name="first", is_default=False)
        )
        second = await taste_profile_repository.upsert(
            TasteProfileFactory.build(user_id=user.id, name="second", is_default=True)
        )
        assert (first.is_default, second.is_default) == (True, False)

    async def test__upsert_checkpoint__default(
        self,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        # The second checkpoint of the first profile comes after another profile started
        for name, batch_index in (("first", 1), ("second", 1), ("first", 2), ("second", 2)):
            await taste_profile_repository.upsert_checkpoint(
                user_id=user.id,
                name=name,
                title=name,
                logic_version="v1.0",
                profiler_metadata={},
                tracks_count=6,
                rated_only=False,
                profile_data=TasteProfileDataFactory.build(),
                batch_index=batch_index,
                periods=None,
            )

        profiles = await taste_profile_repository.get_list(user_id=user.id)
        assert {profile.name: profile.is_default for profile in profiles} == {"first": True, "second": False}

    async def test__upsert__concurrent__one_default(
        self,
        async_session_trans: AsyncSession,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        user_id = (await UserModelFactory.create_async()).id
        await async_session_trans.commit()

        async def upsert(name: str) -> None:
            async with async_session_factory() as session, session.begin():
                await TasteProfileSQLRepository(session).upsert(TasteProfileFactory.build(user_id=user_id, name=name))

        async with async_session_factory() as session, session.begin():
            await TasteProfileSQLRepository(session).upsert(TasteProfileFactory.build(user_id=user_id, name="first"))
            upsert_task = asyncio.create_task(upsert("second"))
            # Long enough for the second one to wait on the first, not committed yet
            await asyncio.wait({upsert_task}, timeout=0.5)
            assert not upsert_task.done()

        await upsert_task

        profiles = await TasteProfileSQLRepository(async_session_trans).get_list(user_id=user_id)
        assert {profile.name: profile.is_default for profile in profiles} == {"first": True, "second": False}

    async def test__upsert_checkpoint__concurrent__one_default(
        self,
        async_session_trans: AsyncSession,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        user_id = (await UserModelFactory.create_async()).id
        await async_session_trans.commit()

        async def upsert_checkpoint(name: str, session: AsyncSession) -> None:
            await TasteProfileSQLRepository(session).upsert_checkpoint(
                user_id=user_id,
                name=name,
                title=name,
                logic_version="v1.0",
                profiler_metadata={},
                tracks_count=6,
                rated_only=False,
                profile_data=TasteProfileDataFactory.build(),
                batch_index=1,
                periods=None,
            )

        async def upsert_second() -> None:
            async with async_session_factory() as session, session.begin():
                await upsert_checkpoint("second", session)

        async with async_session_factory() as session, session.begin():
            await upsert_checkpoint("first", session)
            second_task = asyncio.create_task(upsert_second())
            # Long enough for the second one to wait on the first, not committed yet
            await asyncio.wait({second_task}, timeout=0.5)

        await second_task

        profiles = await TasteProfileSQLRepository(async_session_trans).get_list(user_id=user_id)
        assert {profile.name: profile.is_default for profile in profiles} == {"first": True, "second": False}

    async def test__set_default__concurrent__last_wins(
        self,
        async_session_trans: AsyncSession,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        user_id = (await UserModelFactory.create_async()).id
        await TasteProfileModelFactory.create_async(user_id=user_id, name="summer", is_default=True)
        await TasteProfileModelFactory.create_async(user_id=user_id, name="autumn")
        await TasteProfileModelFactory.create_async(user_id=user_id, name="winter")
        await async_session_trans.commit()

        async def set_default(name: str) -> None:
            async with async_session_factory() as session, session.begin():
                await TasteProfileSQLRepository(session).set_default(user_id=user_id, name=name)

        async with async_session_factory() as session, session.begin():
            await TasteProfileSQLRepository(session).set_default(user_id=user_id, name="autumn")
            winter_task = asyncio.create_task(set_default("winter"))
            # Long enough for the second one to wait on the first, not committed yet
            await asyncio.wait({winter_task}, timeout=0.5)

        await winter_task

        profiles = await TasteProfileSQLRepository(async_session_trans).get_list(user_id=user_id)
        assert {profile.name for profile in profiles if profile.is_default} == {"winter"}

    async def test__delete__concurrent__set_default(
        self,
        async_session_trans: AsyncSession,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        user_id = (await UserModelFactory.create_async()).id
        await TasteProfileModelFactory.create_async(user_id=user_id, name="summer", is_default=True)
        await TasteProfileModelFactory.create_async(user_id=user_id, name="autumn")
        await TasteProfileModelFactory.create_async(user_id=user_id, name="winter")
        await async_session_trans.commit()

        async def set_default() -> None:
            async with async_session_factory() as session, session.begin():
                await TasteProfileSQLRepository(session).set_default(user_id=user_id, name="autumn")

        async with async_session_factory() as session, session.begin():
            await TasteProfileSQLRepository(session).delete(user_id=user_id, name="summer")
            set_default_task = asyncio.create_task(set_default())
            # Long enough for the choice to wait on the deletion, not committed yet
            await asyncio.wait({set_default_task}, timeout=0.5)

        await set_default_task

        # The deletion gave the default to "winter", the latest one: the choice takes it back
        profiles = await TasteProfileSQLRepository(async_session_trans).get_list(user_id=user_id)
        assert {profile.name: profile.is_default for profile in profiles} == {"autumn": True, "winter": False}

    async def test__delete__found(
        self,
        async_session_db: AsyncSession,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        # The user's only profile: no other one to take the default over
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="my-profile", is_default=True)
        other_db = await TasteProfileModelFactory.create_async(name="my-profile")  # Another user
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, profile_id=profile_db.id)

        deleted = await taste_profile_repository.delete(user_id=user.id, name="my-profile")

        assert deleted is True
        assert await taste_profile_repository.get(user_id=user.id, name="my-profile") is None
        assert await taste_profile_repository.get(user_id=other_db.user_id, name="my-profile") is not None
        # The playlist is kept, only its link to the profile is cleared
        stmt = select(PlaylistModel.profile_id).where(PlaylistModel.id == playlist_db.id)
        assert (await async_session_db.execute(stmt)).scalar_one() is None

    async def test__delete__default__latest_created_promoted(
        self,
        async_session_db: AsyncSession,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        older_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="older")
        latest_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="latest")
        await TasteProfileModelFactory.create_async(user_id=user.id, name="chosen", is_default=True)
        await TasteProfileModelFactory.create_async()  # Another user, created last
        # Built again since: the creation counts, not the update
        stmt = (
            update(TasteProfileModel)
            .where(TasteProfileModel.id == older_db.id)
            .values(updated_at=latest_db.updated_at + timedelta(days=1))
        )
        await async_session_db.execute(stmt)

        assert await taste_profile_repository.delete(user_id=user.id, name="chosen") is True

        result = await taste_profile_repository.get_default(user_id=user.id)
        assert result is not None
        assert (result.name, result.updated_at) == ("latest", latest_db.updated_at)

    async def test__delete__other__default_kept(
        self,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, name="chosen", is_default=True)
        await TasteProfileModelFactory.create_async(user_id=user.id, name="latest")

        assert await taste_profile_repository.delete(user_id=user.id, name="latest") is True

        result = await taste_profile_repository.get_default(user_id=user.id)
        assert result is not None
        assert result.name == "chosen"

    async def test__delete__not_found(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        deleted = await taste_profile_repository.delete(user_id=user.id, name="my-profile")
        assert deleted is False

    async def test__upsert_checkpoint__creates_and_updates(
        self,
        async_session_db: AsyncSession,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        profile_data = TasteProfileDataFactory.build()
        periods = ListeningPeriodFactory.batch(size=2)

        await taste_profile_repository.upsert_checkpoint(
            user_id=user.id,
            name="my-profile",
            title="My profile",
            logic_version="v1.0",
            profiler_metadata={},
            tracks_count=100,
            rated_only=True,
            profile_data=profile_data,
            batch_index=3,
            periods=periods,
        )

        stmt = select(TasteProfileModel).where(
            TasteProfileModel.user_id == user.id,
            TasteProfileModel.name == "my-profile",
        )
        row = (await async_session_db.execute(stmt)).scalar_one()
        assert row.checkpoint_batch_index == 3
        assert row.checkpoint_profile is not None
        assert row.title == "My profile"
        assert row.rated_only is True
        assert row.status == TasteProfileStatus.BUILDING

        # Second call updates the checkpoint
        await taste_profile_repository.upsert_checkpoint(
            user_id=user.id,
            name="my-profile",
            title="My profile",
            logic_version="v1.0",
            profiler_metadata={},
            tracks_count=100,
            rated_only=True,
            profile_data=profile_data,
            batch_index=7,
            periods=None,
        )

        await async_session_db.refresh(row)
        assert row.checkpoint_batch_index == 7

    async def test__upsert_checkpoint__periods_none__kept(
        self,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        periods = ListeningPeriodFactory.batch(size=2)

        for batch_index, batch_periods in ((1, periods), (2, None)):
            await taste_profile_repository.upsert_checkpoint(
                user_id=user.id,
                name="my-profile",
                title="My profile",
                logic_version="v1.0",
                profiler_metadata={},
                tracks_count=6,
                rated_only=False,
                profile_data=TasteProfileDataFactory.build(),
                batch_index=batch_index,
                periods=batch_periods,
            )

        checkpoint = await taste_profile_repository.get_checkpoint(user_id=user.id, name="my-profile")

        assert checkpoint is not None
        assert (checkpoint.batch_index, checkpoint.periods) == (2, periods)

    async def test__upsert_checkpoint__periods__replaced(
        self,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        new_periods = ListeningPeriodFactory.batch(size=1)

        # A build started again from scratch saves its own periods over those of the build it replaces
        for batch_periods in (ListeningPeriodFactory.batch(size=2), new_periods):
            await taste_profile_repository.upsert_checkpoint(
                user_id=user.id,
                name="my-profile",
                title="My profile",
                logic_version="v1.0",
                profiler_metadata={},
                tracks_count=6,
                rated_only=False,
                profile_data=TasteProfileDataFactory.build(),
                batch_index=1,
                periods=batch_periods,
            )

        checkpoint = await taste_profile_repository.get_checkpoint(user_id=user.id, name="my-profile")

        assert checkpoint is not None
        assert checkpoint.periods == new_periods

    async def test__get_checkpoint__found(
        self,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        profile_data = TasteProfileDataFactory.build()
        periods = ListeningPeriodFactory.batch(size=3)

        await taste_profile_repository.upsert_checkpoint(
            user_id=user.id,
            name="my-profile",
            title="My profile",
            logic_version="v1.0",
            profiler_metadata={},
            tracks_count=50,
            rated_only=False,
            profile_data=profile_data,
            batch_index=5,
            periods=periods,
        )

        checkpoint = await taste_profile_repository.get_checkpoint(user_id=user.id, name="my-profile")

        assert checkpoint == TasteProfileCheckpoint(profile=profile_data, batch_index=5, periods=periods)

    async def test__get_checkpoint__not_found(
        self,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        result = await taste_profile_repository.get_checkpoint(user_id=uuid.uuid4(), name="my-profile")
        assert result is None

    async def test__get_checkpoint__cleared_after_upsert(
        self,
        async_session_db: AsyncSession,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        await taste_profile_repository.upsert_checkpoint(
            user_id=user.id,
            name="my-profile",
            title="My profile",
            logic_version="v1.0",
            profiler_metadata={},
            tracks_count=100,
            rated_only=False,
            profile_data=TasteProfileDataFactory.build(),
            batch_index=5,
            periods=ListeningPeriodFactory.batch(size=2),
        )

        final_profile = TasteProfileFactory.build(user_id=user.id, name="my-profile")
        await taste_profile_repository.upsert(final_profile)

        stmt = select(
            TasteProfileModel.checkpoint_batch_index,
            TasteProfileModel.checkpoint_profile,
            TasteProfileModel.checkpoint_periods,
        ).where(
            TasteProfileModel.user_id == user.id,
            TasteProfileModel.name == "my-profile",
        )
        row = (await async_session_db.execute(stmt)).one()
        assert tuple(row) == (None, None, None)
