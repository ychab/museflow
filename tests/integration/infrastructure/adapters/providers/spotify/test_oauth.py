import asyncio
import logging
import os
import time
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack
from datetime import timedelta
from unittest import mock

from pydantic import HttpUrl

import pytest
from tenacity import stop_after_attempt

from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter

from tests.integration.utils.wiremock import WireMockContext


class TestSpotifyOAuthAdapter:
    @pytest.fixture
    async def spotify_oauths(
        self,
        request: pytest.FixtureRequest,
        monkeypatch: pytest.MonkeyPatch,
        rate_limiter: RateLimiterPort,
    ) -> AsyncGenerator[tuple[SpotifyOAuthAdapter, SpotifyOAuthAdapter]]:
        """The adapters of two processes (two workers), on one application: they share its budget in Redis."""
        monkeypatch.setattr(SpotifyOAuthAdapter.make_api_call.retry, "stop", stop_after_attempt(1))

        async with AsyncExitStack() as stack:
            first, second = [
                await stack.enter_async_context(
                    SpotifyOAuthAdapter(
                        client_id="dummy-client-id",
                        client_secret="dummy-client-secret",
                        rate_limiter=rate_limiter,
                        rate_limit=request.param["rate_limit"],
                        base_url=HttpUrl(os.environ["WIREMOCK_SPOTIFY_BASE_URL"]),
                        # Don't verify the self-signed cert of WireMock
                        verify_ssl=False,
                        max_retry_wait=request.param["max_retry_wait"],
                    )
                )
                for _ in range(2)
            ]
            yield first, second

    @pytest.mark.parametrize(
        "spotify_oauths",
        [{"rate_limit": RateLimit(hits=2, period=timedelta(seconds=1)), "max_retry_wait": 5}],
        indirect=True,
    )
    async def test__make_api_call__rate_limit__shared_budget(
        self,
        spotify_oauths: tuple[SpotifyOAuthAdapter, SpotifyOAuthAdapter],
        spotify_wiremock: WireMockContext,
    ) -> None:
        first, second = spotify_oauths
        spotify_wiremock.create_mapping(method="GET", url_path="/rate-limit/shared-budget", status=200, json_body={})

        started = time.monotonic()
        await first.make_api_call("GET", "/rate-limit/shared-budget")
        await second.make_api_call("GET", "/rate-limit/shared-budget")
        await first.make_api_call("GET", "/rate-limit/shared-budget")

        # The burst of 2 is spent by the two processes together: the third call waits one interval, 0.5 s after the
        # first hit, whatever the first two calls took
        assert time.monotonic() - started >= 0.49

    @pytest.mark.parametrize(
        "spotify_oauths",
        [{"rate_limit": RateLimit(hits=20, period=timedelta(seconds=30)), "max_retry_wait": 5}],
        indirect=True,
    )
    async def test__make_api_call__rate_limit__retry_after_shared(
        self,
        spotify_oauths: tuple[SpotifyOAuthAdapter, SpotifyOAuthAdapter],
        spotify_wiremock: WireMockContext,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        first, second = spotify_oauths
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/rate-limit/retry-after",
            status=429,
            headers={"Retry-After": "5"},
        )
        spotify_wiremock.create_mapping(method="GET", url_path="/rate-limit/other", status=200, json_body={})

        # 5 + 1 s exceeds the longest wait: the first process gives up, after telling the others
        with pytest.raises(ProviderRateLimitExceededError, match="Spotify rate limit 5 exceeds max wait 5"):
            await first.make_api_call("GET", "/rate-limit/retry-after")

        # The second one never got a 429, yet gives up without calling Spotify
        with (
            caplog.at_level(logging.WARNING),
            pytest.raises(
                ProviderRateLimitExceededError, match="Spotify shared rate limit wait 6s exceeds max wait 5"
            ),
        ):
            await second.make_api_call("GET", "/rate-limit/other")

        assert "Spotify shared rate limit wait 6s exceeds max 5s, aborting" in caplog.text

    @pytest.mark.parametrize(
        "spotify_oauths",
        [{"rate_limit": RateLimit(hits=4, period=timedelta(milliseconds=400)), "max_retry_wait": 5}],
        indirect=True,
    )
    async def test__make_api_call__rate_limit__one_reservation_per_call(
        self,
        spotify_oauths: tuple[SpotifyOAuthAdapter, SpotifyOAuthAdapter],
        rate_limiter: RateLimiterPort,
        spotify_wiremock: WireMockContext,
    ) -> None:
        first, second = spotify_oauths
        spotify_wiremock.create_mapping(method="GET", url_path="/rate-limit/concurrent", status=200, json_body={})

        started = time.monotonic()
        with mock.patch.object(rate_limiter, "reserve", wraps=rate_limiter.reserve) as reserve:
            await asyncio.gather(
                *(oauth.make_api_call("GET", "/rate-limit/concurrent") for oauth in (first, second) for _ in range(8))
            )

        # 16 waiters across two processes: one limiter call each, none polling again for a slot taken by another
        assert reserve.await_count == 16
        # The burst of 4, then one slot every 100 ms: the last one starts 1.2 s after the first
        assert time.monotonic() - started >= 1.19
