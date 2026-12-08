from datetime import UTC
from datetime import datetime

from museflow.application.outputs.security import UserSessionTokens
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.utils.security import format_refresh_token
from museflow.domain.entities.user import User


async def create_user_session(
    user: User,
    uow: UnitOfWorkPort,
    access_token_manager: AccessTokenManagerPort,
    refresh_token_manager: RefreshTokenManagerPort,
) -> UserSessionTokens:
    """Opens a session for a user who just proved who they are (a login, a registration), and issues its tokens.

    Only the hash of the refresh token's secret is stored.
    """
    secret = refresh_token_manager.generate()

    # No periodic task: a user's expired sessions go at their next login
    async with uow:
        await uow.user_sessions.delete_expired(user.id)
        user_session = await uow.user_sessions.create(
            user_id=user.id,
            refresh_token_hash=refresh_token_manager.hash(secret),
            expires_at=datetime.now(UTC) + refresh_token_manager.lifetime,
        )

    return UserSessionTokens(
        access_token=access_token_manager.create(user_id=user.id, session_id=user_session.id),
        refresh_token=format_refresh_token(user_session.id, secret),
        expires_in=access_token_manager.lifetime,
    )
