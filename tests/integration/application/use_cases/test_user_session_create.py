from datetime import UTC
from datetime import datetime
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.user_session_create import create_user_session
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.infrastructure.adapters.database.models import UserSessionModel

from tests.integration.factories.models.user import UserSessionModelFactory


class TestCreateUserSessionUseCase:
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        uow: UnitOfWorkPort,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
    ) -> None:
        tokens = await create_user_session(
            user=user,
            uow=uow,
            access_token_manager=access_token_manager,
            refresh_token_manager=refresh_token_manager,
        )

        claims = access_token_manager.decode(tokens.access_token)
        assert claims.user_id == user.id
        assert tokens.expires_in == access_token_manager.lifetime

        session_id, _, secret = tokens.refresh_token.partition(".")
        assert session_id == str(claims.session_id)
        user_session_db = await async_session_db.get(UserSessionModel, claims.session_id)
        assert user_session_db is not None
        assert user_session_db.user_id == user.id
        assert user_session_db.refresh_token_hash == refresh_token_manager.hash(secret)

    async def test__expired_sessions_deleted(
        self,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        uow: UnitOfWorkPort,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
    ) -> None:
        await UserSessionModelFactory.create_async(
            user_id=user.id, expires_at=datetime.now(UTC) - timedelta(seconds=1)
        )

        tokens = await create_user_session(
            user=user,
            uow=uow,
            access_token_manager=access_token_manager,
            refresh_token_manager=refresh_token_manager,
        )

        # The live one stays: a login on another device leaves this one logged in
        stmt = select(UserSessionModel.id).where(UserSessionModel.user_id == user.id)
        session_ids = set((await async_session_db.execute(stmt)).scalars().all())
        assert session_ids == {user_session.id, access_token_manager.decode(tokens.access_token).session_id}
