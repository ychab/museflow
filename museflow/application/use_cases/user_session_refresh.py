import logging
from datetime import UTC
from datetime import datetime

from museflow.application.outputs.user import UserSessionTokens
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.utils.user_session import format_refresh_token
from museflow.application.utils.user_session import parse_refresh_token
from museflow.domain.entities.user import UserSession
from museflow.domain.exceptions import UserSessionInvalidError

logger = logging.getLogger(__name__)


async def refresh_user_session(
    refresh_token: str,
    uow: UnitOfWorkPort,
    access_token_manager: AccessTokenManagerPort,
    refresh_token_manager: RefreshTokenManagerPort,
) -> UserSessionTokens:
    """Renews the tokens of a session, and replaces its refresh token: each one is used once.

    The token a refresh replaced, sent again while its session is live, can only be a copy, or two refreshes sent at
    once: the session ends, which ends the tokens of whoever holds it, its user's too. They log in again. Any other
    wrong token is only refused: the session id is no secret, and a forged token must not end a session.

    Args:
        refresh_token: The refresh token the client holds.
        uow: The unit of work giving access to the session and user repositories.
        access_token_manager: Signs the new access token.
        refresh_token_manager: Generates and hashes the refresh token's secrets.

    Returns:
        The new access token and the refresh token that replaces the one given.

    Raises:
        UserSessionInvalidError: If the token is malformed, not the current one, its session ended or expired, or its
            user is inactive: the caller can't tell which.
    """
    parsed = parse_refresh_token(refresh_token)
    if parsed is None:
        raise UserSessionInvalidError()

    session_id, secret = parsed
    refresh_token_hash = refresh_token_manager.hash(secret)
    new_secret = refresh_token_manager.generate()
    reused_session: UserSession | None = None
    inactive = False

    async with uow:
        user_session = await uow.user_sessions.rotate(
            session_id=session_id,
            refresh_token_hash=refresh_token_hash,
            new_refresh_token_hash=refresh_token_manager.hash(new_secret),
            expires_at=datetime.now(UTC) + refresh_token_manager.lifetime,
        )

        if user_session is None:
            # Only the token just replaced proves a copy: an unknown or expired session, or another token, end nothing
            stale_session = await uow.user_sessions.get(session_id)
            if (
                stale_session is not None
                and not stale_session.is_expired()
                and stale_session.previous_refresh_token_hash == refresh_token_hash
            ):
                reused_session = stale_session
                await uow.user_sessions.delete(session_id)
        else:
            user = await uow.users.get_by_id(user_session.user_id)
            inactive = user is None or not user.is_active
            if inactive:
                await uow.rollback()

    if reused_session is not None:
        logger.warning(
            f"Refresh token of session {reused_session.id} (user {reused_session.user_id}) used twice: session ended",
            extra={"session_id": str(reused_session.id), "user_id": str(reused_session.user_id)},
        )
    if user_session is None or inactive:
        raise UserSessionInvalidError()

    return UserSessionTokens(
        access_token=access_token_manager.create(user_id=user_session.user_id, session_id=user_session.id),
        refresh_token=format_refresh_token(user_session.id, new_secret),
        expires_in=access_token_manager.lifetime,
    )
