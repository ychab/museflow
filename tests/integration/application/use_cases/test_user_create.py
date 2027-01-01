from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.user import UserCreateInput
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.user_create import create_user
from museflow.infrastructure.adapters.database.models import UserModel

from tests.unit.factories.inputs.user import UserCreateInputFactory


class TestCreateUserUseCase:
    @pytest.fixture
    def user_create_data(self) -> UserCreateInput:
        return UserCreateInputFactory.build(password="testtest")

    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user_create_data: UserCreateInput,
        uow: UnitOfWorkPort,
        password_hasher: PasswordHasherPort,
    ) -> None:
        user = await create_user(user_create_data, uow, password_hasher)

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one_or_none()
        assert user_db
        assert user_db.email == user.email
        assert user_create_data.password is not None
        assert user_db.hashed_password is not None
        assert await password_hasher.verify(user_create_data.password, user_db.hashed_password)
