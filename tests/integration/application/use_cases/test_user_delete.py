import uuid

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.user_delete import delete_user
from museflow.domain.entities.user import User
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import PlaylistType
from museflow.infrastructure.adapters.database.models import EmailTokenModel
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import TrackPlayModel
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.adapters.database.models import UserTrackModel
from museflow.infrastructure.adapters.database.models.base import Base
from museflow.infrastructure.adapters.database.models.llm import LLMUsageModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistTrackModel

from tests.integration.factories.models.auth import AuthProviderStateModelFactory
from tests.integration.factories.models.auth import AuthProviderTokenFactory
from tests.integration.factories.models.blacklist import BlacklistedArtistModelFactory
from tests.integration.factories.models.blacklist import BlacklistedTrackModelFactory
from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.llm import LLMBudgetModelFactory
from tests.integration.factories.models.llm import LLMUsageModelFactory
from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.playlist import PlaylistVerdictModelFactory
from tests.integration.factories.models.taste import TasteProfileBuildModelFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import TrackSkipModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import EmailTokenModelFactory
from tests.integration.factories.models.user import UserIdentityModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.integration.factories.models.user import UserPushSubscriptionModelFactory
from tests.integration.factories.models.user import UserSessionModelFactory


class TestDeleteUserUseCase:
    @pytest.fixture
    async def other_user_db(self, user: User) -> UserModel:
        """Gives both users exactly one row in each table, and one track of the catalog to share."""
        other_user_db = await UserModelFactory.create_async()
        track_db = await TrackModelFactory.create_async()

        for user_id in (user.id, other_user_db.id):
            await AuthProviderStateModelFactory.create_async(user_id=user_id)
            await AuthProviderTokenFactory.create_async(user_id=user_id)
            await BlacklistedArtistModelFactory.create_async(user_id=user_id)
            await BlacklistedTrackModelFactory.create_async(user_id=user_id)

            user_track_db = await UserTrackModelFactory.create_async(
                user_id=user_id, track_id=track_db.id, played_count=1
            )
            await TrackSkipModelFactory.create_async(user_id=user_id, track_id=track_db.id)
            profile_db = await TasteProfileModelFactory.create_async(user_id=user_id)
            await TasteProfileBuildModelFactory.create_async(user_id=user_id)
            playlist_db = await PlaylistModelFactory.create_async(
                user_id=user_id,
                type=PlaylistType.DISCOVERY,
                profile_id=profile_db.id,
                user_track_ids=[user_track_db.id],
            )
            await PlaylistVerdictModelFactory.create_async(user_id=user_id, playlist_id=playlist_db.id)
            await LLMUsageModelFactory.create_async(
                user_id=user_id, profile_id=profile_db.id, playlist_id=playlist_db.id
            )
            await LLMBudgetModelFactory.create_async(user_id=user_id)
            await JobModelFactory.create_async(user_id=user_id)
            await UserIdentityModelFactory.create_async(user_id=user_id)
            user_session_db = await UserSessionModelFactory.create_async(user_id=user_id)
            await UserPushSubscriptionModelFactory.create_async(session_id=user_session_db.id)
            await EmailTokenModelFactory.create_async(purpose=EmailTokenPurpose.EMAIL_CHANGE, user_id=user_id)

        return other_user_db

    async def test__removes_only_the_user_data(
        self,
        async_session_db: AsyncSession,
        user: User,
        other_user_db: UserModel,
        uow: UnitOfWorkPort,
    ) -> None:
        await delete_user(user_id=user.id, uow=uow)

        # Goes through all the tables: a new one fails here until the fixture above fills it.
        tables = Base.metadata.sorted_tables
        counts = {
            table.name: (await async_session_db.execute(select(func.count()).select_from(table))).scalar_one()
            for table in tables
        }
        assert counts == dict.fromkeys(counts, 1)

        owners = {
            table.name: (await async_session_db.execute(select(table.c.user_id))).scalars().all()
            for table in tables
            if "user_id" in table.c
        }
        assert owners == dict.fromkeys(owners, [other_user_db.id])

        stmt_user = select(UserModel.id)
        assert (await async_session_db.execute(stmt_user)).scalars().all() == [other_user_db.id]

        stmt_playlist_track = select(PlaylistModel.user_id).join(
            PlaylistTrackModel,
            PlaylistTrackModel.playlist_id == PlaylistModel.id,
        )
        assert (await async_session_db.execute(stmt_playlist_track)).scalars().all() == [other_user_db.id]

    async def test__links_holding_the_address__deleted(
        self,
        async_session_db: AsyncSession,
        user: User,
        uow: UnitOfWorkPort,
    ) -> None:
        for purpose in (EmailTokenPurpose.PASSWORD_RESET, EmailTokenPurpose.REGISTRATION):
            await EmailTokenModelFactory.create_async(purpose=purpose, email=user.email, user_id=None)
        other_link_db = await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.PASSWORD_RESET, user_id=None
        )

        await delete_user(user_id=user.id, uow=uow)

        stmt = select(EmailTokenModel.email)
        assert (await async_session_db.execute(stmt)).scalars().all() == [other_link_db.email]

    async def test__unknown_user__user_kept(
        self,
        async_session_db: AsyncSession,
        user: User,
        uow: UnitOfWorkPort,
    ) -> None:
        await delete_user(user_id=uuid.uuid4(), uow=uow)

        assert (await async_session_db.execute(select(UserModel.id))).scalars().all() == [user.id]

    async def test__usage_deleted(
        self,
        async_session_db: AsyncSession,
        user: User,
        uow: UnitOfWorkPort,
    ) -> None:
        await LLMUsageModelFactory.create_async(user_id=user.id)
        other_usage_db = await LLMUsageModelFactory.create_async()

        await delete_user(user_id=user.id, uow=uow)

        assert (await async_session_db.execute(select(LLMUsageModel.id))).scalars().all() == [other_usage_db.id]

    async def test__last_listener__track_and_tags_kept(
        self,
        async_session_db: AsyncSession,
        user: User,
        uow: UnitOfWorkPort,
    ) -> None:
        track_db = await TrackModelFactory.create_async(genres=["rock"])
        await UserTrackModelFactory.create_async(user_id=user.id, track_id=track_db.id, played_count=1)

        await delete_user(user_id=user.id, uow=uow)

        assert (await async_session_db.execute(select(UserTrackModel.id))).all() == []
        assert (await async_session_db.execute(select(TrackPlayModel.id))).all() == []
        assert (await async_session_db.execute(select(TrackModel.id, TrackModel.genres))).one() == (
            track_db.id,
            ["rock"],
        )
