import uuid

import httpx

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.user_update import update_user
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import Locale
from museflow.domain.exceptions import UserEmailAlreadyExistsError
from museflow.infrastructure.adapters.database.models import EmailTokenModel
from museflow.infrastructure.adapters.database.models import UserIdentityModel
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.adapters.database.models import UserSessionModel

from tests.integration.factories.models.user import EmailTokenModelFactory
from tests.integration.factories.models.user import UserIdentityModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.integration.factories.models.user import UserSessionModelFactory


class TestUpdateUserUseCase:
    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    async def test__update_email__nominal(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        password_hasher: PasswordHasherPort,
        user_notifier: UserNotifierPort,
        mailpit_client: httpx.AsyncClient,
    ) -> None:
        reset_token_db = await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.PASSWORD_RESET,
            email=user.email,
        )
        email_change_token_db = await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            user_id=user.id,
        )
        await UserIdentityModelFactory.create_async(user_id=user.id)
        user_update_data = UserUpdateInput(email="foo@example.com")

        await update_user(
            user=user,
            user_in=user_update_data,
            keep_session_id=None,
            uow=uow,
            password_hasher=password_hasher,
            notifier=user_notifier,
        )

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one()

        assert user_db.email == user_update_data.email
        assert user_db.hashed_password == user.hashed_password
        # A pending change would replace the admin's email, a reset link of the former address would open the account
        # of whoever registers it next
        email_token_ids = await async_session_db.scalars(
            select(EmailTokenModel.id).where(EmailTokenModel.id.in_([reset_token_db.id, email_change_token_db.id]))
        )
        assert list(email_token_ids) == []
        # The Google account of the former address no longer logs in
        identity_stmt = select(UserIdentityModel).where(UserIdentityModel.user_id == user.id)
        assert await async_session_db.scalar(identity_stmt) is None
        # The password did not change: no notice
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        assert search_response.json()["messages_count"] == 0

    async def test__update_locale_and_client_settings__links_kept(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        password_hasher: PasswordHasherPort,
        user_notifier: UserNotifierPort,
    ) -> None:
        reset_token_db = await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.PASSWORD_RESET,
            email=user.email,
        )
        email_change_token_db = await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            user_id=user.id,
        )

        updated_user = await update_user(
            user=user,
            user_in=UserUpdateInput(locale=Locale.FR, client_settings={"theme": "dark"}),
            keep_session_id=None,
            uow=uow,
            password_hasher=password_hasher,
            notifier=user_notifier,
        )

        assert updated_user.locale == Locale.FR
        user_db = await async_session_db.scalar(select(UserModel).where(UserModel.id == user.id))
        assert user_db is not None
        assert user_db.locale == Locale.FR
        assert user_db.client_settings == {"theme": "dark"}
        assert user_db.email == user.email
        # Neither guards anything: the pending links still open
        email_token_ids = await async_session_db.scalars(
            select(EmailTokenModel.id).where(EmailTokenModel.id.in_([reset_token_db.id, email_change_token_db.id]))
        )
        assert set(email_token_ids) == {reset_token_db.id, email_change_token_db.id}

    async def test__update_email__same_as_before(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        password_hasher: PasswordHasherPort,
        user_notifier: UserNotifierPort,
    ) -> None:
        await UserIdentityModelFactory.create_async(user_id=user.id)
        user_update_data = UserUpdateInput(email=user.email)

        await update_user(
            user=user,
            user_in=user_update_data,
            keep_session_id=None,
            uow=uow,
            password_hasher=password_hasher,
            notifier=user_notifier,
        )

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one()

        assert user_db.email == user_update_data.email == user.email
        # Same address, same owner: still linked
        identity_stmt = select(UserIdentityModel).where(UserIdentityModel.user_id == user.id)
        assert await async_session_db.scalar(identity_stmt) is not None

    async def test__update_email__already_exists(
        self,
        uow: UnitOfWorkPort,
        user: User,
        password_hasher: PasswordHasherPort,
        user_notifier: UserNotifierPort,
    ) -> None:
        other_user_db = await UserModelFactory.create_async()
        user_update_data = UserUpdateInput(email=other_user_db.email)

        with pytest.raises(UserEmailAlreadyExistsError):
            await update_user(
                user=user,
                user_in=user_update_data,
                keep_session_id=None,
                uow=uow,
                password_hasher=password_hasher,
                notifier=user_notifier,
            )

    # An address of the test's own: the test processes share one Mailpit, and each finds its emails by it
    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    async def test__update_password(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        password_hasher: PasswordHasherPort,
        user_notifier: UserNotifierPort,
        mailpit_client: httpx.AsyncClient,
    ) -> None:
        password = "blahblah"
        user_update_data = UserUpdateInput(password=password)

        user_updated = await update_user(
            user=user,
            user_in=user_update_data,
            keep_session_id=None,
            uow=uow,
            password_hasher=password_hasher,
            notifier=user_notifier,
        )

        stmt = select(UserModel).where(UserModel.id == user_updated.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one()

        assert user_db.hashed_password is not None
        assert await password_hasher.verify(password, user_db.hashed_password) is True
        # The owner is told, should someone else have changed it
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == ["Your MuseFlow password changed"]

    async def test__update_password__other_sessions_ended(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        password_hasher: PasswordHasherPort,
        user_notifier: UserNotifierPort,
    ) -> None:
        other_session_db = await UserSessionModelFactory.create_async(user_id=user.id)
        other_user_session_db = await UserSessionModelFactory.create_async()

        await update_user(
            user=user,
            user_in=UserUpdateInput(password="blahblah"),
            keep_session_id=user_session.id,
            uow=uow,
            password_hasher=password_hasher,
            notifier=user_notifier,
        )

        stmt = select(UserSessionModel.id)
        session_ids = set((await async_session_db.execute(stmt)).scalars().all())
        assert other_session_db.id not in session_ids
        assert session_ids == {user_session.id, other_user_session_db.id}

    async def test__update_password__no_session_kept(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        password_hasher: PasswordHasherPort,
        user_notifier: UserNotifierPort,
    ) -> None:
        await update_user(
            user=user,
            user_in=UserUpdateInput(password="blahblah"),
            keep_session_id=None,
            uow=uow,
            password_hasher=password_hasher,
            notifier=user_notifier,
        )

        assert await async_session_db.get(UserSessionModel, user_session.id) is None

    async def test__update_email__sessions_kept(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        password_hasher: PasswordHasherPort,
        user_notifier: UserNotifierPort,
    ) -> None:
        other_session_db = await UserSessionModelFactory.create_async(user_id=user.id)

        await update_user(
            user=user,
            user_in=UserUpdateInput(email="foo@example.com"),
            keep_session_id=user_session.id,
            uow=uow,
            password_hasher=password_hasher,
            notifier=user_notifier,
        )

        assert await async_session_db.get(UserSessionModel, other_session_db.id) is not None
