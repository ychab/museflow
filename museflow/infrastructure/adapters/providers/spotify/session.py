import asyncio
import logging
from typing import Any
from typing import Final

import httpx

from museflow.application.mappers.auth import to_auth_token_create_input
from museflow.application.mappers.auth import to_auth_token_update_input
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.mappers.auth import to_token_payload
from museflow.infrastructure.adapters.http import RateLimitRetry
from museflow.infrastructure.adapters.http import to_error_label
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyRefreshTokenInvalidError
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyTokenExpiredError
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.settings.spotify import spotify_settings

logger = logging.getLogger(__name__)


class SpotifyOAuthSessionClient:
    """A user's Spotify session, which refreshes the token before it expires, and again on a 401.

    A lock keeps this session's coroutines to one refresh, and a compare-and-swap in the database keeps a token
    refreshed or reconnected by another session meanwhile.
    """

    _RECONNECT_MESSAGE: Final[str] = "Spotify refresh token is no longer valid: reconnect the provider."

    def __init__(
        self,
        user: User,
        auth_token: OAuthProviderUserToken,
        uow: UnitOfWorkPort,
        oauth_client: SpotifyOAuthAdapter,
        token_buffer_seconds: int = spotify_settings.TOKEN_BUFFER_SECONDS,
    ) -> None:
        self.user = user
        self.auth_token = auth_token
        self.uow = uow
        self.oauth_client = oauth_client
        self.token_buffer_seconds = token_buffer_seconds

        self._refresh_lock = asyncio.Lock()

    async def execute(
        self,
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
        ignored_status_codes: frozenset[int] | None = None,
    ) -> dict[str, Any]:
        """Calls the API, after a refresh when the token is about to expire; on a 401, refreshes and calls once more.

        Args:
            ignored_status_codes: Not logged as errors: the caller handles them.

        Raises:
            ProviderAuthTokenNotFoundError: If the refresh token has expired or been revoked by
                Spotify (`invalid_grant`). The stored token is discarded and the user must
                reconnect via the OAuth sign-in flow.
            ProviderRateLimitExceededError: If Spotify still rate limits the call past the retries.
            ProviderRequestError: If Spotify fails the refresh, refuses the refreshed token, or still refuses or fails
                the call past the retries.
        """
        if self.auth_token.is_expired(buffer_seconds=self.token_buffer_seconds):
            await self._refresh_token_safely()

        current_access_token = self.auth_token.token_access

        try:
            response = await self.oauth_client.make_api_call(
                method=method,
                endpoint=endpoint,
                token_payload=to_token_payload(self.auth_token),
                params=params,
                json_data=json_data,
                ignored_status_codes=ignored_status_codes,
            )

        except SpotifyTokenExpiredError:
            await self._refresh_token_safely(stale_access_token=current_access_token)

            try:
                return await self.oauth_client.make_api_call(
                    method=method,
                    endpoint=endpoint,
                    token_payload=to_token_payload(self.auth_token),
                    params=params,
                    json_data=json_data,
                    ignored_status_codes=ignored_status_codes,
                )
            except SpotifyTokenExpiredError as e:
                logger.warning(
                    f"Spotify {method} {endpoint} refused the refreshed token", extra={"user_id": str(self.user.id)}
                )
                raise ProviderRequestError(f"Spotify {method} {endpoint} failed") from e
            except RateLimitRetry as e:
                raise ProviderRateLimitExceededError("Spotify rate limit exceeded after max retries") from e
            except httpx.HTTPError as e:
                raise ProviderRequestError(f"Spotify {method} {endpoint} failed") from e

        except RateLimitRetry as e:
            raise ProviderRateLimitExceededError("Spotify rate limit exceeded after max retries") from e
        except httpx.HTTPError as e:
            raise ProviderRequestError(f"Spotify {method} {endpoint} failed") from e

        return response

    async def _refresh_token_safely(self, stale_access_token: str | None = None) -> None:
        """Refreshes the access token, once for all the coroutines of this session.

        When another session replaced the stored token meanwhile, its token is taken over instead.

        Args:
            stale_access_token: The token a 401 refused: no refresh when the token held is another one already.
                None for a refresh before expiry.

        Raises:
            ProviderAuthTokenNotFoundError: If Spotify rejects the refresh token (`invalid_grant`) and no other
                session replaced it: the stored token is discarded so the user must reconnect via the OAuth sign-in
                flow.
            ProviderRequestError: If Spotify fails the refresh any other way.
        """
        if self._should_skip_refresh(stale_access_token):
            return

        async with self._refresh_lock:
            # Again: another coroutine may have refreshed while this one waited for the lock
            if self._should_skip_refresh(stale_access_token):
                return

            # The lock only guards this session's coroutines: another session of the user (a concurrent request,
            # a reconnect) may replace the stored token at any time, so each write below holds only if the token is
            # still the one this session read (compare-and-swap); otherwise the newer token wins.
            stale_token = self.auth_token

            try:
                token_payload = await self.oauth_client.refresh_access_token(stale_token.token_refresh)
            except SpotifyRefreshTokenInvalidError as e:
                async with self.uow as uow:
                    discarded = await uow.auth_tokens.delete(
                        user_id=self.user.id,
                        provider=MusicProvider.SPOTIFY,
                        expected_token_refresh=stale_token.token_refresh,
                    )
                    auth_token = (
                        None
                        if discarded
                        else await uow.auth_tokens.get(user_id=self.user.id, provider=MusicProvider.SPOTIFY)
                    )

                if auth_token is None:
                    logger.warning(
                        "Spotify refresh token invalid — user must reconnect",
                        extra={"user_id": str(self.user.id), "provider": MusicProvider.SPOTIFY},
                    )
                    raise ProviderAuthTokenNotFoundError(self._RECONNECT_MESSAGE) from e
                self.auth_token = auth_token
                return
            except httpx.HTTPError as e:
                logger.warning(
                    f"Spotify token refresh failed: {to_error_label(e)}", extra={"user_id": str(self.user.id)}
                )
                raise ProviderRequestError("Spotify token refresh failed") from e
            except ValueError as e:  # an answer that is no JSON, or of another shape
                # No traceback nor chaining: a ValidationError quotes the answer, its tokens included
                logger.warning(
                    f"Spotify token refresh in an unexpected shape: {type(e).__name__}",
                    extra={"user_id": str(self.user.id)},
                )
                raise ProviderRequestError("Spotify token refresh in an unexpected shape") from None

            # Committed right away: the new token must survive a later failure of the command
            async with self.uow as uow:
                auth_token = await uow.auth_tokens.update(
                    user_id=self.user.id,
                    provider=MusicProvider.SPOTIFY,
                    auth_token_in=to_auth_token_update_input(token_payload),
                    expected_token_access=stale_token.token_access,
                )

                if auth_token is None:
                    auth_token = await uow.auth_tokens.get(user_id=self.user.id, provider=MusicProvider.SPOTIFY)
                if auth_token is None:
                    # Deleted meanwhile, e.g. by a session whose refresh token Spotify rejected once this refresh
                    # rotated it, before this one was saved: the token Spotify just issued is valid, so it is saved.
                    auth_token = await uow.auth_tokens.upsert(
                        user_id=self.user.id,
                        provider=MusicProvider.SPOTIFY,
                        auth_token_in=to_auth_token_create_input(token_payload),
                    )

            self.auth_token = auth_token

    def _should_skip_refresh(self, stale_access_token: str | None) -> bool:
        if stale_access_token is None:
            return not self.auth_token.is_expired(buffer_seconds=self.token_buffer_seconds)

        return self.auth_token.token_access != stale_access_token
