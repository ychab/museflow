import logging
from collections.abc import Callable
from types import TracebackType
from typing import Any
from typing import Self
from typing import cast

import httpx
from httpx import codes

from pydantic import HttpUrl

from tenacity import RetryCallState
from tenacity import retry
from tenacity import retry_if_exception
from tenacity import stop_after_attempt
from tenacity import wait_exponential
from tenacity.wait import wait_base

from museflow.infrastructure.settings.app import app_settings


def _is_retryable_error(exception: BaseException) -> bool:
    if isinstance(exception, httpx.HTTPStatusError):
        return exception.response.status_code == codes.TOO_MANY_REQUESTS or exception.response.status_code >= 500

    if isinstance(exception, httpx.RequestError):
        return True

    return False


class RateLimitRetry(Exception):
    """Signal to retry after the delay a provider asked for, which `WaitRetryAfter` waits instead of its backoff.

    Deliberately not a `tenacity.TryAgain`: since tenacity 9.2, `reraise=True` unwraps an exhausted `TryAgain` into its
    cause (the raw HTTP 429), which would bypass the `*RateLimitExceededError` conversion done by the callers.
    """

    def __init__(self, delay: float) -> None:
        super().__init__(f"Retry in {delay} seconds")
        self.delay = delay


class WaitRetryAfter(wait_base):
    """Waits the delay of a `RateLimitRetry`, the fallback strategy for any other retried error.

    The provider's delay alone: a backoff added on top would only wait longer than asked.
    """

    def __init__(self, fallback: wait_base) -> None:
        self._fallback = fallback

    def __call__(self, retry_state: RetryCallState) -> float:
        exception = retry_state.outcome.exception() if retry_state.outcome else None
        if isinstance(exception, RateLimitRetry):
            return exception.delay

        return self._fallback(retry_state)


class HttpClientMixin:
    """The httpx client of an HTTP adapter, its retries on transient errors and its lifecycle.

    Shared by the provider and the LLM clients: split it only if their retry or transport needs diverge.
    """

    def __init__(self, base_url: HttpUrl, verify_ssl: bool = True, timeout: float = 30.0) -> None:
        self._base_url = base_url
        self._client: httpx.AsyncClient = httpx.AsyncClient(
            verify=verify_ssl,
            timeout=timeout,
            follow_redirects=True,
        )

    @property
    def base_url(self) -> HttpUrl:
        return self._base_url

    @retry(
        retry=retry_if_exception(_is_retryable_error),
        wait=wait_exponential(multiplier=1, min=2, max=60),
        stop=stop_after_attempt(app_settings.HTTP_MAX_RETRIES),
        reraise=True,
    )
    async def make_api_call(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        response = await self._client.request(
            method=method.upper(),
            url=f"{str(self._base_url).rstrip('/')}{endpoint}",
            headers=headers,
            params=params,
            json=json_data,
        )
        response.raise_for_status()

        if response.status_code == codes.NO_CONTENT:
            return {}

        return cast(dict[str, Any], response.json())

    async def close(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.close()


def to_error_label(error: httpx.HTTPError) -> str:
    """The status, or the class of a network error, whose message is often empty (a timeout)."""
    return str(error.response.status_code) if isinstance(error, httpx.HTTPStatusError) else type(error).__name__


def log_retry(logger: logging.Logger, service: str, max_attempts: int) -> Callable[[RetryCallState], None]:
    """A tenacity `before_sleep`: one warning per failed attempt that another one follows, without traceback.

    The path alone, never the query string: a search holds names of artists and tracks.
    """

    def log_attempt(retry_state: RetryCallState) -> None:
        exception = retry_state.outcome.exception()  # type: ignore[union-attr]
        error = cast(
            httpx.HTTPStatusError | httpx.RequestError,
            exception.__cause__ if isinstance(exception, RateLimitRetry) else exception,
        )

        label = to_error_label(error)
        method, path = error.request.method, error.request.url.path
        attempt, delay = retry_state.attempt_number, retry_state.upcoming_sleep

        logger.warning(
            f"{service} error {label} on {method} {path}, attempt {attempt}/{max_attempts}, retrying in {delay:.0f}s",
            extra={"error": label, "method": method, "path": path, "attempt": attempt, "delay": delay},
        )

    return log_attempt
