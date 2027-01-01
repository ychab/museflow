from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.security import PasswordHasherPort
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.adapters.database.models import UserSessionModel
from museflow.infrastructure.entrypoints.cli.commands.users.update import users_update_logic


class TestUsersUpdateLogic:
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        password_hasher: PasswordHasherPort,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        email = "new@museflow.com"
        password = "new-password"

        await users_update_logic(user.id, user_in=UserUpdateInput(email=email, password=password))

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one()

        assert user_db is not None
        assert user_db.email == email
        assert user_db.is_active is True
        assert user_db.hashed_password is not None
        assert await password_hasher.verify(password, user_db.hashed_password) is True

    async def test__password__every_session_ended(
        self,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
    ) -> None:
        await users_update_logic(user.id, user_in=UserUpdateInput(password="new-password"))

        assert await async_session_db.get(UserSessionModel, user_session.id) is None
