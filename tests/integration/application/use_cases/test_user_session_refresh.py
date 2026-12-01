import asyncio
import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

import pytest

from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.security import TokenCipherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.user_session_refresh import refresh_user_session
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.domain.exceptions import UserSessionInvalidError
from museflow.infrastructure.adapters.database.models import UserSessionModel
from museflow.infrastructure.adapters.database.unit_of_work import SQLUnitOfWork

from tests.integration.factories.models.user import UserSessionModelFactory


class TestRefreshUserSessionUseCase:
    @pytest.fixture
    def secret(self, refresh_token_manager: RefreshTokenManagerPort) -> str:
        return refresh_token_manager.generate()

    @pytest.fixture
    async def user_session(
        self,
        request: pytest.FixtureRequest,
        user: User,
        secret: str,
        refresh_token_manager: RefreshTokenManagerPort,
    ) -> UserSession:
        """A session whose current refresh token holds `secret`."""
        params = getattr(request, "param", {})
        user_session_db = await UserSessionModelFactory.create_async(
            user_id=user.id,
            refresh_token_hash=refresh_token_manager.hash(secret),
            **params,
        )
        return user_session_db.to_entity()

    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        secret: str,
        uow: UnitOfWorkPort,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
    ) -> None:
        tokens = await refresh_user_session(
            refresh_token=f"{user_session.id}.{secret}",
            uow=uow,
            access_token_manager=access_token_manager,
            refresh_token_manager=refresh_token_manager,
        )

        claims = access_token_manager.decode(tokens.access_token)
        assert claims.session_id == user_session.id
        assert claims.user_id == user_session.user_id

        _, _, new_secret = tokens.refresh_token.partition(".")
        user_session_db = await async_session_db.get(UserSessionModel, user_session.id)
        assert user_session_db is not None
        assert user_session_db.refresh_token_hash == refresh_token_manager.hash(new_secret)
        # Sliding: a session in use never expires
        assert user_session_db.expires_at > user_session.expires_at

    async def test__reused(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        secret: str,
        uow: UnitOfWorkPort,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        await refresh_user_session(
            refresh_token=f"{user_session.id}.{secret}",
            uow=uow,
            access_token_manager=access_token_manager,
            refresh_token_manager=refresh_token_manager,
        )

        with caplog.at_level(logging.WARNING), pytest.raises(UserSessionInvalidError):
            await refresh_user_session(
                refresh_token=f"{user_session.id}.{secret}",
                uow=uow,
                access_token_manager=access_token_manager,
                refresh_token_manager=refresh_token_manager,
            )

        assert f"Refresh token of session {user_session.id} (user {user_session.user_id}) used twice" in caplog.text
        assert await async_session_db.get(UserSessionModel, user_session.id) is None

    async def test__concurrent(
        self,
        async_session_trans: AsyncSession,
        user_session: UserSession,
        secret: str,
        async_session_factory: async_sessionmaker[AsyncSession],
        token_cipher: TokenCipherPort,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
    ) -> None:
        await async_session_trans.commit()

        # Two clients of one session (two tabs) refreshing at once, each in a transaction of its own
        results = await asyncio.gather(
            *(
                refresh_user_session(
                    refresh_token=f"{user_session.id}.{secret}",
                    uow=SQLUnitOfWork(async_session_factory, token_cipher),
                    access_token_manager=access_token_manager,
                    refresh_token_manager=refresh_token_manager,
                )
                for _ in range(2)
            ),
            return_exceptions=True,
        )

        # One wins the compare-and-set, the other finds the token used: a reuse, which ends the session
        assert sorted(type(result).__name__ for result in results) == ["UserSessionInvalidError", "UserSessionTokens"]
        stmt = select(UserSessionModel.id).where(UserSessionModel.id == user_session.id)
        assert (await async_session_trans.execute(stmt)).scalar_one_or_none() is None

    async def test__wrong_secret(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        uow: UnitOfWorkPort,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # The session id is readable in any access token: a forged secret must not end the session
        with caplog.at_level(logging.WARNING), pytest.raises(UserSessionInvalidError):
            await refresh_user_session(
                refresh_token=f"{user_session.id}.{refresh_token_manager.generate()}",
                uow=uow,
                access_token_manager=access_token_manager,
                refresh_token_manager=refresh_token_manager,
            )

        assert caplog.text == ""
        assert await async_session_db.get(UserSessionModel, user_session.id) is not None

    @pytest.mark.parametrize("user_session", [{"expires_at": datetime.now(UTC) - timedelta(seconds=1)}], indirect=True)
    async def test__expired(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        secret: str,
        uow: UnitOfWorkPort,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
    ) -> None:
        with pytest.raises(UserSessionInvalidError):
            await refresh_user_session(
                refresh_token=f"{user_session.id}.{secret}",
                uow=uow,
                access_token_manager=access_token_manager,
                refresh_token_manager=refresh_token_manager,
            )

        # No evidence of a copy: left for the next login to delete
        assert await async_session_db.get(UserSessionModel, user_session.id) is not None

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__inactive(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        secret: str,
        uow: UnitOfWorkPort,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
    ) -> None:
        with pytest.raises(UserSessionInvalidError):
            await refresh_user_session(
                refresh_token=f"{user_session.id}.{secret}",
                uow=uow,
                access_token_manager=access_token_manager,
                refresh_token_manager=refresh_token_manager,
            )

        # Rolled back: the token the client holds is still the current one, should the account be activated again
        user_session_db = await async_session_db.get(UserSessionModel, user_session.id)
        assert user_session_db is not None
        assert user_session_db.refresh_token_hash == refresh_token_manager.hash(secret)
