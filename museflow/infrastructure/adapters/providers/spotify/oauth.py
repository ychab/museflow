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
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.exceptions import RateLimiterUnavailableError
from museflow.domain.value_objects.auth import OAuthProviderTokenPayload
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.domain.value_objects.rate_limit import RateLimitSlot
from museflow.infrastructure.adapters.http import HttpClientMixin
from museflow.infrastructure.adapters.http import RateLimitRetry
from museflow.infrastructure.adapters.http import WaitRetryAfter
from museflow.infrastructure.adapters.http import log_retry
from museflow.infrastructure.adapters.http import to_error_label
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyApiError
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyRefreshTokenInvalidError
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyTokenExpiredError
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_token_payload
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyToken
from museflow.infrastructure.adapters.providers.spotify.types import SpotifyScope
from museflow.infrastructure.observability.telemetry.metrics.provider import ProviderMetrics
from museflow.infrastructure.observability.telemetry.metrics.provider import RateLimitSource
from museflow.infrastructure.settings.spotify import spotify_settings
from museflow.infrastructure.utils.text import to_storable

logger = logging.getLogger(__name__)


def _is_retryable_error(exception: BaseException) -> bool:
    if isinstance(
        exception,
        (SpotifyTokenExpiredError, SpotifyRefreshTokenInvalidError, ProviderRateLimitExceededError, SpotifyApiError),
    ):
        return False  # handled by the session or the caller, never retried here

    if isinstance(exception, httpx.HTTPStatusError):
        return exception.response.status_code == codes.TOO_MANY_REQUESTS or exception.response.status_code >= 500

    if isinstance(exception, (httpx.RequestError, RateLimitRetry)):
        return True

    return False


class SpotifyOAuthAdapter(HttpClientMixin, ProviderOAuthPort):
    """Spotify's OAuth and Web API calls, retried on transient errors.

    The API calls share one budget with every process (`rate_limiter`), and a 429 pauses them all for its Retry-After.
    """

    # Accepted risk: when the rate limiter cannot answer (Redis down), the calls go on without it, as each process did
    # before it was shared: Spotify's own limit still holds, its 429s retried after their Retry-After by the process
    # that got them. Left alone for a while, so that an outage costs neither a timeout nor a warning per call.
    _RATE_LIMITER_RETRY_DELAY: Final[timedelta] = timedelta(seconds=30)
    # The longest pause a Retry-After imposes on every process: a header of any size would lock them all out, and
    # overflow a timedelta past about 10^14 seconds. A longer ban still stops each call that meets it.
    _MAX_SHARED_WAIT_SECONDS: Final[int] = 3600
    # A search waits a moment for most of its slots: only a wait long enough to look like a hang is logged
    _MIN_LOGGED_WAIT: Final[timedelta] = timedelta(seconds=5)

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
        total_timeout: float | None = None,
    ) -> None:
        """
        Args:
            total_timeout: In seconds, for a whole API call, its retries and waits for the rate limit included; None
                sets no limit. The token calls are out of it: one cut before its answer is saved could lose the
                refresh token Spotify just replaced.
        """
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
        self.total_timeout = total_timeout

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

        return to_domain_token_payload(SpotifyToken(**to_storable(response.json())))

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
            # Spotify answers 400 + {"error": "invalid_grant"} for a revoked or expired refresh token: the end of the
            # token's life, not an infrastructure failure, which the caller logs with the user's context.
            if response.status_code == codes.BAD_REQUEST and response.json().get("error") == "invalid_grant":
                raise SpotifyRefreshTokenInvalidError()

            logger.error(
                f"Spotify token refresh failed: HTTP {response.status_code}",
                extra={"status_code": response.status_code},
            )

        response.raise_for_status()

        return to_domain_token_payload(SpotifyToken(**to_storable(response.json())), refresh_token)

    async def request_app_token(self) -> SpotifyToken:
        """The application's own token (client credentials flow), for the public catalogue: no user, no refresh."""
        response = await self._client.post(
            url=str(self.token_endpoint),
            headers={
                "Authorization": self._get_basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials"},
        )

        if response.is_error:
            logger.error(
                f"Spotify app token request failed: HTTP {response.status_code}",
                extra={"status_code": response.status_code},
            )

        response.raise_for_status()

        return SpotifyToken(**to_storable(response.json()))

    async def make_api_call(  # type: ignore[override]  # not retried itself: `_send` is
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
        headers = {"Content-Type": "application/json"} | (headers or {})
        if token_payload:
            headers["Authorization"] = f"{token_payload.token_type} {token_payload.access_token}"

        try:
            async with asyncio.timeout(self.total_timeout):
                return await self._send(
                    method,
                    endpoint,
                    headers=headers,
                    params=params,
                    json_data=json_data,
                    ignored_status_codes=ignored_status_codes,
                )
        except TimeoutError as e:
            logger.warning(f"Spotify {method} {endpoint} took more than {self.total_timeout}s, aborting")
            raise ProviderRequestError(f"Spotify {method} {endpoint} timed out") from e
        except httpx.HTTPError as e:
            # Out of the retries: an attempt that another one follows is no error
            error = to_error_label(e)
            logger.exception(
                f"Spotify API error {error} on {method} {endpoint}",
                extra={"error": error, "method": method, "endpoint": endpoint},
            )
            raise

    @retry(
        retry=retry_if_exception(_is_retryable_error),
        wait=WaitRetryAfter(fallback=wait_exponential(multiplier=1, min=2, max=60)),
        stop=stop_after_attempt(spotify_settings.HTTP_MAX_RETRIES),
        before_sleep=log_retry(logger, "Spotify", spotify_settings.HTTP_MAX_RETRIES),
        reraise=True,
    )
    async def _send(
        self,
        method: str,
        endpoint: str,
        *,
        headers: dict[str, str],
        params: dict[str, Any] | None,
        json_data: dict[str, Any] | None,
        ignored_status_codes: frozenset[int] | None,
    ) -> dict[str, Any]:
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
            # Never retried: the session refreshes the token first
            if e.response.status_code == codes.UNAUTHORIZED:
                raise SpotifyTokenExpiredError() from e

            if e.response.status_code == codes.TOO_MANY_REQUESTS:
                ProviderMetrics.record_rate_limited(MusicProvider.SPOTIFY, RateLimitSource.HTTP_429)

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

                    raise RateLimitRetry(delay=wait_seconds) from e

            if ignored_status_codes and e.response.status_code in ignored_status_codes:
                raise SpotifyApiError.from_response(e.response) from e

            raise

        # Some writes answer 200 with an empty body (DELETE /me/library), not a 204, and the commands of the player may
        # answer 200 with a text that is no JSON (PUT /me/player/pause)
        if (
            response.status_code == codes.NO_CONTENT
            or not response.content
            or (method.upper() == "PUT" and endpoint.startswith("/me/player/"))
        ):
            return {}

        return cast(dict[str, Any], to_storable(response.json()))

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
            ProviderMetrics.record_rate_limited(MusicProvider.SPOTIFY, RateLimitSource.SHARED_LIMIT)

            logger.warning(
                f"Spotify shared rate limit wait {wait_seconds:.0f}s exceeds max {self.max_retry_wait}s, aborting",
                extra={"wait_seconds": wait_seconds, "max_retry_wait": self.max_retry_wait},
            )
            raise ProviderRateLimitExceededError(
                f"Spotify shared rate limit wait {wait_seconds:.0f}s exceeds max wait {self.max_retry_wait}"
            )

        # A slot that starts now counts too: it gives the share of the calls that wait
        ProviderMetrics.record_rate_limit_wait(MusicProvider.SPOTIFY, slot.wait)

        # Accepted risk: a slot whose call never comes (the task cancelled while it waits) is lost, not given back.
        # The budget then serves fewer calls than it could, never more than Spotify allows.
        if wait_seconds > 0:
            if slot.wait >= self._MIN_LOGGED_WAIT:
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
