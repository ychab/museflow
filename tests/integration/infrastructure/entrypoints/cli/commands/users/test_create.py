from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.ports.security import PasswordHasherPort
from museflow.domain.enums import Locale
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.entrypoints.cli.commands.users.create import users_create_logic


class TestUsersCreateLogic:
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        password_hasher: PasswordHasherPort,
    ) -> None:
        email = "test@example.com"
        password = "testtest"

        user = await users_create_logic(email, password, Locale.FR)
        assert user is not None

        stmt = select(UserModel).where(UserModel.email == email)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one()

        assert user_db is not None
        assert user_db.id == user.id
        assert user_db.email == user.email == email
        assert user_db.locale == Locale.FR
        assert user_db.is_active is True
        assert user_db.hashed_password is not None
        assert await password_hasher.verify(password, user_db.hashed_password) is True
