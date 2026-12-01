from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.user_update import update_user
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.domain.exceptions import UserEmailAlreadyExistsError
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.adapters.database.models import UserSessionModel

from tests.integration.factories.models.user import UserModelFactory
from tests.integration.factories.models.user import UserSessionModelFactory


class TestUpdateUserUseCase:
    async def test__update_email__nominal(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        password_hasher: PasswordHasherPort,
    ) -> None:
        user_update_data = UserUpdateInput(email="foo@example.com")

        await update_user(
            user=user,
            user_in=user_update_data,
            keep_session_id=None,
            uow=uow,
            password_hasher=password_hasher,
        )

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one()

        assert user_db.email == user_update_data.email
        assert user_db.hashed_password == user.hashed_password

    async def test__update_email__same_as_before(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        password_hasher: PasswordHasherPort,
    ) -> None:
        user_update_data = UserUpdateInput(email=user.email)

        await update_user(
            user=user,
            user_in=user_update_data,
            keep_session_id=None,
            uow=uow,
            password_hasher=password_hasher,
        )

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one()

        assert user_db.email == user_update_data.email == user.email

    async def test__update_email__already_exists(
        self,
        uow: UnitOfWorkPort,
        user: User,
        password_hasher: PasswordHasherPort,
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
            )

    async def test__update_password(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        password_hasher: PasswordHasherPort,
    ) -> None:
        password = "blahblah"
        user_update_data = UserUpdateInput(password=password)

        user_updated = await update_user(
            user=user,
            user_in=user_update_data,
            keep_session_id=None,
            uow=uow,
            password_hasher=password_hasher,
        )

        stmt = select(UserModel).where(UserModel.id == user_updated.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one()

        assert await password_hasher.verify(password, user_db.hashed_password) is True

    async def test__update_password__other_sessions_ended(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        password_hasher: PasswordHasherPort,
    ) -> None:
        other_session_db = await UserSessionModelFactory.create_async(user_id=user.id)
        other_user_session_db = await UserSessionModelFactory.create_async()

        await update_user(
            user=user,
            user_in=UserUpdateInput(password="blahblah"),
            keep_session_id=user_session.id,
            uow=uow,
            password_hasher=password_hasher,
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
    ) -> None:
        await update_user(
            user=user,
            user_in=UserUpdateInput(password="blahblah"),
            keep_session_id=None,
            uow=uow,
            password_hasher=password_hasher,
        )

        assert await async_session_db.get(UserSessionModel, user_session.id) is None

    async def test__update_email__sessions_kept(
        self,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        password_hasher: PasswordHasherPort,
    ) -> None:
        other_session_db = await UserSessionModelFactory.create_async(user_id=user.id)

        await update_user(
            user=user,
            user_in=UserUpdateInput(email="foo@example.com"),
            keep_session_id=user_session.id,
            uow=uow,
            password_hasher=password_hasher,
        )

        assert await async_session_db.get(UserSessionModel, other_session_db.id) is not None
