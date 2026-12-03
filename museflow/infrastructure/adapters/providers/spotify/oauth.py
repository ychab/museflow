import asyncio
import base64
import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any
from typing import Final
from typing import cast
from urllib.parse import urlencode

import httpx
from httpx import codes

from pydantic import AnyUrl
from pydantic import HttpUrl

from tenacity import retry
from tenacity import retry_if_exception
from tenacity import stop_after_attempt
from tenacity import wait_exponential

from museflow.application.ports.providers.oauth import ProviderOAuthPort
from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import RateLimiterUnavailableError
from museflow.domain.value_objects.auth import OAuthProviderTokenPayload
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.domain.value_objects.rate_limit import RateLimitSlot
from museflow.infrastructure.adapters.http import HttpClientMixin
from museflow.infrastructure.adapters.http import RateLimitRetry
from museflow.infrastructure.adapters.http import WaitRetryAfter
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyApiError
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyRefreshTokenInvalidError
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyTokenExpiredError
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_token_payload
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyToken
from museflow.infrastructure.adapters.providers.spotify.types import SpotifyScope
from museflow.infrastructure.config.settings.spotify import spotify_settings

logger = logging.getLogger(__name__)


def _is_retryable_error(exception: BaseException) -> bool:
    if isinstance(
        exception,
        (SpotifyTokenExpiredError, SpotifyRefreshTokenInvalidError, ProviderRateLimitExceededError, SpotifyApiError),
    ):
        return False  # Let the Session handler deal with this!

    if isinstance(exception, httpx.HTTPStatusError):  # Retry 429 and 5xx only
        return exception.response.status_code == codes.TOO_MANY_REQUESTS or exception.response.status_code >= 500

    # Retry network error OR manual retry signal (used for 429 with header)
    if isinstance(exception, (httpx.RequestError, RateLimitRetry)):
        return True  # Raised once we already slept as asked by the provider

    return False


class SpotifyOAuthAdapter(HttpClientMixin, ProviderOAuthPort):
    """An asynchronous Spotify API client with OAuth and automatic token refresh.

    This adapter includes robust retry logic for handling transient network errors and
    rate limiting (429 Too Many Requests). Its API calls share one budget with every process (`rate_limiter`), and
    a 429 pauses them all for its Retry-After.
    """

    # Accepted risk: when the rate limiter cannot answer (Redis down), the calls go on without it, as each process did
    # before it was shared: Spotify's own limit still holds, its 429s retried after their Retry-After by the process
    # that got them. Left alone for a while, so that an outage costs neither a timeout nor a warning per call.
    _RATE_LIMITER_RETRY_DELAY: Final[timedelta] = timedelta(seconds=30)
    # The longest pause a Retry-After imposes on every process: a header of any size would lock them all out, and
    # overflow a timedelta past about 10^14 seconds. A longer ban still stops each call that meets it.
    _MAX_SHARED_WAIT_SECONDS: Final[int] = 3600

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        rate_limiter: RateLimiterPort,
        rate_limit: RateLimit,
        redirect_uri: AnyUrl | None = None,
        base_url: HttpUrl | None = None,
        auth_endpoint: HttpUrl | None = None,
        token_endpoint: HttpUrl | None = None,
        verify_ssl: bool = True,
        timeout: float = 30.0,
        token_buffer_seconds: int = 300,
        max_retry_wait: int = 60,
    ) -> None:
        super().__init__(
            base_url=base_url or HttpUrl("https://api.spotify.com/v1"),
            verify_ssl=verify_ssl,
            timeout=timeout,
        )

        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.token_buffer_seconds = token_buffer_seconds
        self.max_retry_wait = max_retry_wait

        self._rate_limiter = rate_limiter
        self._rate_limit = rate_limit
        self._rate_limiter_skipped_until = datetime.min.replace(tzinfo=UTC)

        self._auth_endpoint = auth_endpoint or HttpUrl("https://accounts.spotify.com/authorize")
        self._token_endpoint = token_endpoint or HttpUrl("https://accounts.spotify.com/api/token")

    @property
    def token_endpoint(self) -> HttpUrl:
        return self._token_endpoint

    def get_authorization_url(self, state: str) -> str:
        redirect_uri = self._get_redirect_uri()
        params = {
            "client_id": self.client_id,
            "response_type": "code",
            "redirect_uri": str(redirect_uri),
            "scope": SpotifyScope.required_scopes(),
            "state": state,
        }

        return f"{self._auth_endpoint}?{urlencode(params)}"

    async def exchange_code_for_token(self, code: str) -> OAuthProviderTokenPayload:
        redirect_uri = self._get_redirect_uri()

        response = await self._client.post(
            url=str(self.token_endpoint),
            headers={
                "Authorization": self._get_basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": str(redirect_uri),
            },
        )

        if response.is_error:
            logger.error(
                f"Spotify token exchange failed: HTTP {response.status_code}",
                extra={
                    "status_code": response.status_code,
                    "redirect_uri": str(redirect_uri),
                },
            )

        response.raise_for_status()

        return to_domain_token_payload(SpotifyToken(**response.json()))

    async def refresh_access_token(self, refresh_token: str) -> OAuthProviderTokenPayload:
        response = await self._client.post(
            url=str(self.token_endpoint),
            headers={
                "Authorization": self._get_basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )

        if response.is_error:
            # Spotify returns 400 + {"error": "invalid_grant"} for revoked/expired refresh tokens.
            # This is an expected lifecycle event, not an infra failure — the caller handles it
            # and logs it with user context (see SpotifyOAuthSessionClient._refresh_token_safely),
            # so we deliberately skip the generic error log below.
            if response.status_code == codes.BAD_REQUEST and response.json().get("error") == "invalid_grant":
                raise SpotifyRefreshTokenInvalidError()

            logger.error(
                f"Spotify token refresh failed: HTTP {response.status_code}",
                extra={"status_code": response.status_code},
            )

        response.raise_for_status()

        return to_domain_token_payload(SpotifyToken(**response.json()), refresh_token)

    @retry(
        retry=retry_if_exception(_is_retryable_error),
        wait=WaitRetryAfter(fallback=wait_exponential(multiplier=1, min=2, max=60)),  # 2 + 4 + 8 + 16 + 32 = 62 s
        stop=stop_after_attempt(spotify_settings.HTTP_MAX_RETRIES),
        reraise=True,
    )
    async def make_api_call(
        self,
        method: str,
        endpoint: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
        token_payload: OAuthProviderTokenPayload | None = None,
        ignored_status_codes: frozenset[int] | None = None,
    ) -> dict[str, Any]:
        """Makes an authenticated API call to the Spotify API.

        This method includes retry logic for transient errors and rate limiting.
        It specifically handles the `Retry-After` header from Spotify for 429 responses.
        """
        headers = {"Content-Type": "application/json"} | (headers or {})
        if token_payload:
            headers["Authorization"] = f"{token_payload.token_type} {token_payload.access_token}"

        await self._wait_for_rate_limit()

        try:
            response = await self._client.request(
                method=method.upper(),
                url=f"{str(self.base_url).rstrip('/')}{endpoint}",
                headers=headers,
                params=params,
                json=json_data,
            )
            response.raise_for_status()

        except httpx.HTTPStatusError as e:
            # Explicitly check for 401 first to bypass retry logic
            if e.response.status_code == codes.UNAUTHORIZED:
                raise SpotifyTokenExpiredError() from e

            # Special handling for 429 with Retry-After header returned by Spotify
            if e.response.status_code == codes.TOO_MANY_REQUESTS:
                if retry_after := e.response.headers.get("Retry-After"):
                    wait_seconds = int(retry_after) + 1
                    # Told to every process, even when this one gives up: the others would only meet the same 429.
                    # Accepted risk: the slots already handed out still start before the new date; their calls meet
                    # the 429 too, and their retry takes a slot after it.
                    await self._postpone_rate_limit(
                        timedelta(seconds=min(wait_seconds, self._MAX_SHARED_WAIT_SECONDS))
                    )

                    if wait_seconds > self.max_retry_wait:
                        logger.warning(
                            f"Spotify rate limit wait {retry_after}s exceeds max {self.max_retry_wait}s, aborting",
                            extra={"retry_after": retry_after, "max_retry_wait": self.max_retry_wait},
                        )
                        raise ProviderRateLimitExceededError(
                            f"Spotify rate limit {retry_after} exceeds max wait {self.max_retry_wait}"
                        ) from e

                    logger.debug(f"Spotify rate limit exceeded, retrying in {retry_after} seconds")
                    raise RateLimitRetry(delay=wait_seconds) from e

            if ignored_status_codes and e.response.status_code in ignored_status_codes:
                raise SpotifyApiError(status_code=e.response.status_code) from e

            logger.exception(
                f"Spotify API error {e.response.status_code} on {method} {endpoint}",
                extra={
                    "status_code": e.response.status_code,
                    "method": method,
                    "endpoint": endpoint,
                },
            )
            raise e

        # Some writes answer 200 with an empty body (DELETE /me/library), not a 204
        if response.status_code == codes.NO_CONTENT or not response.content:
            return {}

        return cast(dict[str, Any], response.json())

    async def _wait_for_rate_limit(self) -> None:
        """Takes the next slot of the shared budget, then waits until it starts.

        Raises:
            ProviderRateLimitExceededError: If the slot starts after `max_retry_wait`.
        """
        slot = await self._reserve_rate_limit()
        if slot is None:
            return

        wait_seconds = slot.wait.total_seconds()
        if not slot.reserved:
            logger.warning(
                f"Spotify shared rate limit wait {wait_seconds:.0f}s exceeds max {self.max_retry_wait}s, aborting",
                extra={"wait_seconds": wait_seconds, "max_retry_wait": self.max_retry_wait},
            )
            raise ProviderRateLimitExceededError(
                f"Spotify shared rate limit wait {wait_seconds:.0f}s exceeds max wait {self.max_retry_wait}"
            )

        # Accepted risk: a slot whose call never comes (the task cancelled while it waits) is lost, not given back.
        # The budget then serves fewer calls than it could, never more than Spotify allows.
        if wait_seconds > 0:
            logger.debug(f"Spotify shared rate limit reached, calling in {wait_seconds:.1f} seconds")
            await asyncio.sleep(wait_seconds)

    async def _reserve_rate_limit(self) -> RateLimitSlot | None:
        if datetime.now(UTC) < self._rate_limiter_skipped_until:
            return None

        try:
            return await self._rate_limiter.reserve(
                RateLimitScope.PROVIDER_SPOTIFY,
                self.client_id,
                self._rate_limit,
                timedelta(seconds=self.max_retry_wait),
            )
        except RateLimiterUnavailableError:
            self._rate_limiter_skipped_until = datetime.now(UTC) + self._RATE_LIMITER_RETRY_DELAY
            return None

    async def _postpone_rate_limit(self, delay: timedelta) -> None:
        if datetime.now(UTC) < self._rate_limiter_skipped_until:
            return

        try:
            await self._rate_limiter.postpone(RateLimitScope.PROVIDER_SPOTIFY, self.client_id, self._rate_limit, delay)
        except RateLimiterUnavailableError:
            self._rate_limiter_skipped_until = datetime.now(UTC) + self._RATE_LIMITER_RETRY_DELAY

    def _get_redirect_uri(self) -> AnyUrl:
        # Only the authorisation flow needs one: a library, which only refreshes tokens, is built without.
        if self.redirect_uri is None:
            raise ValueError("A redirect URI is required for the authorisation flow")
        return self.redirect_uri

    def _get_basic_auth_header(self) -> str:
        credentials = f"{self.client_id}:{self.client_secret}"
        encoded = base64.b64encode(credentials.encode()).decode()
        return f"Basic {encoded}"
