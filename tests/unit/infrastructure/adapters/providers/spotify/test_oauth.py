import logging
from collections.abc import Iterable
from datetime import datetime
from datetime import timedelta
from typing import Any
from unittest import mock
from urllib.parse import parse_qs
from urllib.parse import urlencode
from urllib.parse import urlparse

import httpx
from httpx import codes

from pydantic import HttpUrl

import pytest
from opentelemetry.sdk.metrics.export import HistogramDataPoint
from opentelemetry.sdk.metrics.export import NumberDataPoint
from pytest_httpx import HTTPXMock
from time_machine import TimeMachineFixture

from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.exceptions import RateLimiterUnavailableError
from museflow.domain.value_objects.auth import OAuthProviderTokenPayload
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.domain.value_objects.rate_limit import RateLimitSlot
from museflow.infrastructure.adapters.http import RateLimitRetry
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyApiError
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyRefreshTokenInvalidError
from museflow.infrastructure.adapters.providers.spotify.exceptions import SpotifyTokenExpiredError
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter

from tests.conftest import MetricsCollector


class TestSpotifyOAuthAdapter:
    @pytest.fixture
    def mock_tenacity_sleep(self) -> Iterable[mock.AsyncMock]:
        retry_controller = SpotifyOAuthAdapter._send.retry
        original_sleep = retry_controller.sleep

        retry_controller.sleep = mock.AsyncMock(return_value=None)
        yield retry_controller.sleep
        retry_controller.sleep = original_sleep

    @pytest.fixture
    def mock_sleep(self) -> Iterable[mock.AsyncMock]:
        # Patches asyncio.sleep to check that OUR code called it (tenacity's sleep is handled by mock_tenacity_sleep).
        with mock.patch("asyncio.sleep", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__get_authorization_url(self, spotify_oauth: SpotifyOAuthAdapter) -> None:
        spotify_token_payload = "dummy-token-payload"

        url = spotify_oauth.get_authorization_url(state=spotify_token_payload)

        parsed = urlparse(str(url))
        query_params = parse_qs(parsed.query)

        assert parsed.scheme == "https"
        assert parsed.netloc == "accounts.spotify.com"
        assert parsed.path == "/authorize"
        assert query_params["client_id"] == ["dummy-client-id"]
        assert query_params["response_type"] == ["code"]
        assert query_params["redirect_uri"] == ["https://app.example.com/spotify/callback"]
        assert query_params["scope"] == [
            "playlist-modify-public playlist-modify-private user-modify-playback-state user-library-modify"
        ]
        assert query_params["state"] == [spotify_token_payload]

    async def test__authorization_flow__no_redirect_uri(self, mock_rate_limiter: mock.AsyncMock) -> None:
        # The adapter of a library only refreshes tokens: it has no redirect URI to start or end a flow with.
        async with SpotifyOAuthAdapter(
            client_id="dummy-client-id",
            client_secret="dummy-client-secret",
            rate_limiter=mock_rate_limiter,
            rate_limit=RateLimit(hits=20, period=timedelta(seconds=30)),
        ) as client:
            with pytest.raises(ValueError, match="A redirect URI is required for the authorisation flow"):
                client.get_authorization_url(state="dummy-state")
            with pytest.raises(ValueError, match="A redirect URI is required for the authorisation flow"):
                await client.exchange_code_for_token("dummy-code")

    async def test__exchange_code_for_token__nominal(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        httpx_mock: HTTPXMock,
        frozen_time: datetime,
    ) -> None:
        code = "test-code"
        form_data: dict[str, Any] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": str(spotify_oauth.redirect_uri),
        }
        response_json: dict[str, Any] = {
            "token_type": "bearer",
            "access_token": "dummy-access-token",
            "refresh_token": "dummy-refresh-token",
            "expires_in": 3600,
        }

        httpx_mock.add_response(
            url=str(spotify_oauth.token_endpoint),
            method="POST",
            match_headers={
                "Authorization": spotify_oauth._get_basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            match_content=urlencode(form_data).encode("utf-8"),
            json=response_json,
        )

        token_payload = await spotify_oauth.exchange_code_for_token(code)

        assert token_payload.token_type == response_json["token_type"]
        assert token_payload.access_token == response_json["access_token"]
        assert token_payload.refresh_token == response_json["refresh_token"]
        assert token_payload.expires_at == frozen_time + timedelta(seconds=response_json["expires_in"])

    async def test__exchange_code_for_token__unstorable_token_type__replaced(
        self, spotify_oauth: SpotifyOAuthAdapter, httpx_mock: HTTPXMock
    ) -> None:
        httpx_mock.add_response(
            json={
                "token_type": "some\x00type",
                "access_token": "dummy-access-token",
                "refresh_token": "dummy-refresh-token",
                "expires_in": 3600,
            }
        )

        token_payload = await spotify_oauth.exchange_code_for_token("dummy")

        assert token_payload.token_type == "some type"

    async def test__exchange_code_for_token__exception_http_status(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(status_code=400, json={"detail": "Bad Request"})

        with pytest.raises(httpx.HTTPStatusError, match="Bad Request"):
            await spotify_oauth.exchange_code_for_token("test")

    @pytest.mark.parametrize("response_json_extra", [{}, {"refresh_token": "dummy-new-refresh_token"}])
    async def test__refresh_access_token__nominal(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        httpx_mock: HTTPXMock,
        frozen_time: datetime,
        response_json_extra: dict[str, Any],
    ) -> None:
        old_refresh_token = "dummy-old-refresh-token"

        form_data: dict[str, Any] = {
            "grant_type": "refresh_token",
            "refresh_token": old_refresh_token,
        }
        response_json: dict[str, Any] = {
            "token_type": "bearer",
            "access_token": "dummy-access-token",
            "expires_in": 3600,
            **response_json_extra,
        }

        httpx_mock.add_response(
            url=str(spotify_oauth.token_endpoint),
            method="POST",
            match_headers={
                "Authorization": spotify_oauth._get_basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            match_content=urlencode(form_data).encode("utf-8"),
            json=response_json,
        )

        token_payload = await spotify_oauth.refresh_access_token(old_refresh_token)

        assert token_payload.token_type == response_json["token_type"]
        assert token_payload.access_token == response_json["access_token"]
        assert token_payload.refresh_token == response_json.get("refresh_token", old_refresh_token)
        assert token_payload.expires_at == frozen_time + timedelta(seconds=response_json["expires_in"])

    async def test__refresh_access_token__unstorable_token_type__replaced(
        self, spotify_oauth: SpotifyOAuthAdapter, httpx_mock: HTTPXMock
    ) -> None:
        httpx_mock.add_response(
            json={
                "token_type": "some\x00type",
                "access_token": "dummy-access-token",
                "refresh_token": "dummy-refresh-token",
                "expires_in": 3600,
            }
        )

        token_payload = await spotify_oauth.refresh_access_token("dummy")

        assert token_payload.token_type == "some type"

    async def test__refresh_access_token__exception_http_status(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        httpx_mock: HTTPXMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(status_code=400, json={"detail": "Bad Request"})

        with caplog.at_level(logging.ERROR), pytest.raises(httpx.HTTPStatusError, match="Bad Request"):
            await spotify_oauth.refresh_access_token("dummy-refresh-token")

        assert len(caplog.records) == 1
        assert caplog.records[0].levelno == logging.ERROR

    async def test__refresh_access_token__invalid_grant(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        httpx_mock: HTTPXMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(status_code=400, json={"error": "invalid_grant"})

        with caplog.at_level(logging.ERROR), pytest.raises(SpotifyRefreshTokenInvalidError):
            await spotify_oauth.refresh_access_token("dummy-refresh-token")

        # No generic error log here — the caller (session client) logs this with user context.
        assert not caplog.records

    @pytest.mark.parametrize("method", ["get", "post", "put", "patch", "delete", "head"])
    async def test__make_api_call__nominal(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        httpx_mock: HTTPXMock,
        token_payload: OAuthProviderTokenPayload,
        method: str,
    ) -> None:
        response_json: dict[str, Any] = {"succeed": True}

        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method=method.upper(),
            match_headers={
                "Authorization": f"{token_payload.token_type} {token_payload.access_token}",
                "Content-Type": "application/json",
            },
            json=response_json,
        )

        response_data = await spotify_oauth.make_api_call(
            method=method,
            endpoint="/foo/bar",
            token_payload=token_payload,
        )
        assert response_data == response_json

    async def test__make_api_call__unstorable_characters__replaced(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        httpx_mock: HTTPXMock,
        token_payload: OAuthProviderTokenPayload,
    ) -> None:
        httpx_mock.add_response(json={"items": [{"name": "Some\x00Track", "popularity": 12}]})

        response_data = await spotify_oauth.make_api_call(
            method="get", endpoint="/foo/bar", token_payload=token_payload
        )

        assert response_data == {"items": [{"name": "Some Track", "popularity": 12}]}

    async def test__make_api_call__no_content(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        httpx_mock: HTTPXMock,
        token_payload: OAuthProviderTokenPayload,
    ) -> None:
        httpx_mock.add_response(status_code=codes.NO_CONTENT)

        response_data = await spotify_oauth.make_api_call(
            method="GET",
            endpoint="/foo/bar",
            token_payload=token_payload,
        )
        assert response_data == {}

    async def test__make_api_call__no_token_payload(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            json={"ok": True},
        )

        result = await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar")

        request = httpx_mock.get_requests()[0]
        assert "Authorization" not in request.headers
        assert result == {"ok": True}

    async def test__make_api_call__custom_headers(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            json={"ok": True},
        )

        await spotify_oauth.make_api_call(
            method="GET",
            endpoint="/foo/bar",
            headers={"X-Custom": "value"},
            token_payload=token_payload,
        )

        request = httpx_mock.get_requests()[0]
        assert request.headers["X-Custom"] == "value"
        assert request.headers["Authorization"] == f"{token_payload.token_type} {token_payload.access_token}"

    async def test__make_api_call__retry__not_on_401(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.UNAUTHORIZED,
        )

        with pytest.raises(SpotifyTokenExpiredError):
            await spotify_oauth.make_api_call(
                method="GET",
                endpoint="/foo/bar",
                token_payload=token_payload,
            )

        assert len(httpx_mock.get_requests()) == 1

    async def test__make_api_call__retry__not_on_404(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.NOT_FOUND,
        )

        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            await spotify_oauth.make_api_call(
                method="GET",
                endpoint="/foo/bar",
                token_payload=token_payload,
            )

        assert exc_info.value.response.status_code == codes.NOT_FOUND
        assert len(httpx_mock.get_requests()) == 1

    async def test__make_api_call__retry__not_on_generic_error(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_exception(RuntimeError("Unexpected crash"))

        with pytest.raises(RuntimeError, match="Unexpected crash"):
            await spotify_oauth.make_api_call(
                method="GET",
                endpoint="/foo/bar",
                token_payload=token_payload,
            )

        assert len(httpx_mock.get_requests()) == 1

    async def test__make_api_call__retry__server_error(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar?q=Some%20Artist",
            method="GET",
            status_code=codes.INTERNAL_SERVER_ERROR,  # 500
        )
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar?q=Some%20Artist",
            method="GET",
            status_code=codes.SERVICE_UNAVAILABLE,  # 503
        )
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar?q=Some%20Artist",
            method="GET",
            status_code=codes.OK,  # 200
            json={"success": True},
        )

        with caplog.at_level(logging.WARNING):
            response = await spotify_oauth.make_api_call(
                method="GET",
                endpoint="/foo/bar",
                params={"q": "Some Artist"},
                token_payload=token_payload,
            )

        assert response == {"success": True}
        assert len(httpx_mock.get_requests()) == 3
        # Never the query string, which tells what the user listens to
        assert caplog.messages == [
            "Spotify error 500 on GET /v1/foo/bar, attempt 1/5, retrying in 2s",
            "Spotify error 503 on GET /v1/foo/bar, attempt 2/5, retrying in 2s",
        ]
        assert [(record.levelno, record.exc_info) for record in caplog.records] == [(logging.WARNING, None)] * 2

    async def test__make_api_call__retry__network_error(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_exception(httpx.ReadTimeout(""))
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.OK,
            json={"success": True},
        )

        with caplog.at_level(logging.WARNING):
            response = await spotify_oauth.make_api_call(
                method="GET",
                endpoint="/foo/bar",
                token_payload=token_payload,
            )

        assert response == {"success": True}
        assert len(httpx_mock.get_requests()) == 2
        assert caplog.messages == ["Spotify error ReadTimeout on GET /v1/foo/bar, attempt 1/5, retrying in 2s"]

    async def test__make_api_call__retry__max_attempts_exceeded(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.INTERNAL_SERVER_ERROR,
            is_reusable=True,
        )

        with caplog.at_level(logging.WARNING), pytest.raises(httpx.HTTPStatusError) as exc_info:
            await spotify_oauth.make_api_call(
                method="GET",
                endpoint="/foo/bar",
                token_payload=token_payload,
            )

        assert exc_info.value.response.status_code == codes.INTERNAL_SERVER_ERROR
        assert len(httpx_mock.get_requests()) == 5
        assert [record.levelno for record in caplog.records] == [logging.WARNING] * 4 + [logging.ERROR]
        assert caplog.messages[-1] == "Spotify API error 500 on GET /foo/bar"
        assert caplog.records[-1].exc_info is not None

    async def test__make_api_call__retry__network_error__max_attempts_exceeded(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_exception(httpx.ReadTimeout(""), is_reusable=True)

        with caplog.at_level(logging.WARNING), pytest.raises(httpx.ReadTimeout):
            await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        assert [record.levelno for record in caplog.records] == [logging.WARNING] * 4 + [logging.ERROR]
        assert caplog.messages[-1] == "Spotify API error ReadTimeout on GET /foo/bar"
        assert caplog.records[-1].exc_info is not None

    async def test__make_api_call__retry__rate_limit__max_attempts_exceeded(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.TOO_MANY_REQUESTS,
            headers={"Retry-After": "1"},
            is_reusable=True,
        )

        with caplog.at_level(logging.WARNING), pytest.raises(RateLimitRetry):
            await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        # An expected error, which the session explains to the user: no traceback
        assert len(httpx_mock.get_requests()) == 5
        assert [(record.levelno, record.exc_info) for record in caplog.records] == [(logging.WARNING, None)] * 4

    async def test__make_api_call__retry__rate_limit__with_header(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        mock_sleep: mock.AsyncMock,
        collect_metrics: MetricsCollector,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        retry_after: int = 1
        expected_attempt: int = 2  # One 429 then one 200
        expected_wait: int = retry_after + 1  # Waits 1 + 1 = 2 seconds, once

        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.TOO_MANY_REQUESTS,
            headers={"Retry-After": f"{retry_after}"},
        )
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.OK,
            json={"success": True},
        )

        with caplog.at_level(logging.WARNING):
            response = await spotify_oauth.make_api_call(
                method="GET",
                endpoint="/foo/bar",
                token_payload=token_payload,
            )

        mock_tenacity_sleep.assert_awaited_once_with(expected_wait)
        mock_sleep.assert_not_awaited()

        assert response == {"success": True}
        assert len(httpx_mock.get_requests()) == expected_attempt

        assert caplog.messages == ["Spotify error 429 on GET /v1/foo/bar, attempt 1/5, retrying in 2s"]

        points = collect_metrics()
        [refused] = points["museflow.provider.rate_limited"]
        assert isinstance(refused, NumberDataPoint)
        assert refused.value == 1
        assert refused.attributes == {"museflow.provider.name": "spotify", "museflow.rate_limit.source": "http_429"}
        # Both attempts took a slot that started at once
        [wait] = points["museflow.provider.rate_limit_wait"]
        assert isinstance(wait, HistogramDataPoint)
        assert (wait.count, wait.sum) == (2, 0)
        assert wait.bucket_counts[0] == 2

    async def test__make_api_call__retry__rate_limit__with_header__exceeds_max_wait(
        self,
        token_payload: OAuthProviderTokenPayload,
        mock_rate_limiter: mock.AsyncMock,
        httpx_mock: HTTPXMock,
    ) -> None:
        retry_after: int = 100
        max_retry_wait: int = 10  # retry_after + 1 = 101 > 10

        async with SpotifyOAuthAdapter(
            client_id="dummy-client-id",
            client_secret="dummy-client-secret",
            rate_limiter=mock_rate_limiter,
            rate_limit=RateLimit(hits=20, period=timedelta(seconds=30)),
            redirect_uri=HttpUrl("https://app.example.com/spotify/callback"),
            max_retry_wait=max_retry_wait,
        ) as client:
            httpx_mock.add_response(
                url=f"{client.base_url}/foo/bar",
                method="GET",
                status_code=codes.TOO_MANY_REQUESTS,
                headers={"Retry-After": f"{retry_after}"},
            )

            with pytest.raises(ProviderRateLimitExceededError):
                await client.make_api_call(
                    method="GET",
                    endpoint="/foo/bar",
                    token_payload=token_payload,
                )

        assert len(httpx_mock.get_requests()) == 1

    async def test__make_api_call__total_timeout(
        self,
        token_payload: OAuthProviderTokenPayload,
        mock_rate_limiter: mock.AsyncMock,
    ) -> None:
        # The wait for a slot counts too: Spotify is never called
        mock_rate_limiter.reserve.return_value = RateLimitSlot(reserved=True, wait=timedelta(seconds=30))

        async with SpotifyOAuthAdapter(
            client_id="dummy-client-id",
            client_secret="dummy-client-secret",
            rate_limiter=mock_rate_limiter,
            rate_limit=RateLimit(hits=20, period=timedelta(seconds=30)),
            total_timeout=0.01,
        ) as client:
            with pytest.raises(ProviderRequestError, match="timed out"):
                await client.make_api_call(method="PUT", endpoint="/foo/bar", token_payload=token_payload)

    async def test__make_api_call__retry__rate_limit__without_header(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        collect_metrics: MetricsCollector,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.TOO_MANY_REQUESTS,
        )
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.OK,
            json={"success": True},
        )

        response = await spotify_oauth.make_api_call(
            method="GET",
            endpoint="/foo/bar",
            token_payload=token_payload,
        )
        assert response == {"success": True}
        assert len(httpx_mock.get_requests()) == 2

        [refused] = collect_metrics()["museflow.provider.rate_limited"]
        assert isinstance(refused, NumberDataPoint)
        assert refused.value == 1
        assert refused.attributes == {"museflow.provider.name": "spotify", "museflow.rate_limit.source": "http_429"}

    async def test__make_api_call__ignored_status_code__no_log(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="PUT",
            status_code=codes.NOT_FOUND,
        )

        with caplog.at_level(logging.ERROR), pytest.raises(SpotifyApiError) as exc_info:
            await spotify_oauth.make_api_call(
                method="PUT",
                endpoint="/foo/bar",
                token_payload=token_payload,
                ignored_status_codes=frozenset({codes.NOT_FOUND}),
            )

        assert exc_info.value.status_code == codes.NOT_FOUND
        assert not caplog.records

    async def test__make_api_call__not_ignored_status_code__logs(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        httpx_mock: HTTPXMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="PUT",
            status_code=codes.NOT_FOUND,
        )

        with caplog.at_level(logging.ERROR), pytest.raises(httpx.HTTPStatusError):
            await spotify_oauth.make_api_call(
                method="PUT",
                endpoint="/foo/bar",
                token_payload=token_payload,
            )

        assert len(caplog.records) == 1
        assert caplog.records[0].levelno == logging.ERROR

    async def test__make_api_call__rate_limit__waits_for_its_slot(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        mock_rate_limiter: mock.AsyncMock,
        httpx_mock: HTTPXMock,
        mock_sleep: mock.AsyncMock,
        collect_metrics: MetricsCollector,
    ) -> None:
        mock_rate_limiter.reserve.return_value = RateLimitSlot(wait=timedelta(seconds=2), reserved=True)
        httpx_mock.add_response(url=f"{spotify_oauth.base_url}/foo/bar", method="GET", json={})

        await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        mock_rate_limiter.reserve.assert_awaited_once_with(
            RateLimitScope.PROVIDER_SPOTIFY,
            "dummy-client-id",
            RateLimit(hits=20, period=timedelta(seconds=30)),
            timedelta(seconds=5),
        )
        mock_sleep.assert_awaited_once_with(2.0)

        points = collect_metrics()
        [wait] = points["museflow.provider.rate_limit_wait"]
        assert isinstance(wait, HistogramDataPoint)
        assert (wait.count, wait.sum) == (1, 2)
        assert wait.attributes == {"museflow.provider.name": "spotify"}
        # A call that waited its turn is not refused
        assert "museflow.provider.rate_limited" not in points

    @pytest.mark.parametrize(
        ("wait", "expected_messages"),
        [
            pytest.param(timedelta(seconds=4.9), [], id="short"),
            pytest.param(
                timedelta(seconds=5), ["Spotify shared rate limit reached, calling in 5.0 seconds"], id="long"
            ),
        ],
    )
    async def test__make_api_call__rate_limit__logs_a_long_wait_only(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        mock_rate_limiter: mock.AsyncMock,
        httpx_mock: HTTPXMock,
        mock_sleep: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
        wait: timedelta,
        expected_messages: list[str],
    ) -> None:
        mock_rate_limiter.reserve.return_value = RateLimitSlot(wait=wait, reserved=True)
        httpx_mock.add_response(url=f"{spotify_oauth.base_url}/foo/bar", method="GET", json={})

        with caplog.at_level(logging.DEBUG, logger="museflow"):
            await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        assert caplog.messages == expected_messages

    async def test__make_api_call__rate_limit__slot_too_late(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        mock_rate_limiter: mock.AsyncMock,
        httpx_mock: HTTPXMock,
        caplog: pytest.LogCaptureFixture,
        collect_metrics: MetricsCollector,
    ) -> None:
        mock_rate_limiter.reserve.return_value = RateLimitSlot(wait=timedelta(seconds=90), reserved=False)

        with (
            caplog.at_level(logging.WARNING),
            pytest.raises(
                ProviderRateLimitExceededError, match="Spotify shared rate limit wait 90s exceeds max wait 5"
            ),
        ):
            await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        assert "Spotify shared rate limit wait 90s exceeds max 5s, aborting" in caplog.text
        assert httpx_mock.get_requests() == []

        points = collect_metrics()
        [refused] = points["museflow.provider.rate_limited"]
        assert isinstance(refused, NumberDataPoint)
        assert refused.value == 1
        assert refused.attributes == {
            "museflow.provider.name": "spotify",
            "museflow.rate_limit.source": "shared_limit",
        }
        assert "museflow.provider.rate_limit_wait" not in points

    async def test__make_api_call__rate_limiter_unavailable__skipped_for_a_while(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        mock_rate_limiter: mock.AsyncMock,
        httpx_mock: HTTPXMock,
        frozen_time: datetime,
        time_machine: TimeMachineFixture,
    ) -> None:
        mock_rate_limiter.reserve.side_effect = RateLimiterUnavailableError("The rate limiter cannot answer")
        httpx_mock.add_response(url=f"{spotify_oauth.base_url}/foo/bar", method="GET", json={}, is_reusable=True)

        await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)
        time_machine.shift(timedelta(seconds=29))
        await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        # The calls went on without the limiter, asked again only once the delay is over
        assert mock_rate_limiter.reserve.await_count == 1
        assert len(httpx_mock.get_requests()) == 2

        time_machine.shift(timedelta(seconds=1))
        await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        assert mock_rate_limiter.reserve.await_count == 2

    async def test__make_api_call__rate_limiter_unavailable__retry_after_not_shared(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        mock_rate_limiter: mock.AsyncMock,
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        mock_sleep: mock.AsyncMock,
    ) -> None:
        mock_rate_limiter.reserve.side_effect = RateLimiterUnavailableError("The rate limiter cannot answer")
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.TOO_MANY_REQUESTS,
            headers={"Retry-After": "1"},
        )
        httpx_mock.add_response(url=f"{spotify_oauth.base_url}/foo/bar", method="GET", json={"success": True})

        response = await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        # The process still honours the Retry-After itself
        assert response == {"success": True}
        mock_tenacity_sleep.assert_awaited_once_with(2)
        mock_sleep.assert_not_awaited()
        mock_rate_limiter.postpone.assert_not_awaited()

    async def test__make_api_call__retry__rate_limit__postpone_unavailable(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        mock_rate_limiter: mock.AsyncMock,
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        mock_sleep: mock.AsyncMock,
    ) -> None:
        mock_rate_limiter.postpone.side_effect = RateLimiterUnavailableError("The rate limiter cannot answer")
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.TOO_MANY_REQUESTS,
            headers={"Retry-After": "1"},
        )
        httpx_mock.add_response(url=f"{spotify_oauth.base_url}/foo/bar", method="GET", json={"success": True})

        response = await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        assert response == {"success": True}
        mock_tenacity_sleep.assert_awaited_once_with(2)
        mock_sleep.assert_not_awaited()
        mock_rate_limiter.postpone.assert_awaited_once_with(
            RateLimitScope.PROVIDER_SPOTIFY,
            "dummy-client-id",
            RateLimit(hits=20, period=timedelta(seconds=30)),
            timedelta(seconds=2),
        )
        # The retry no longer asks the limiter that just failed
        assert mock_rate_limiter.reserve.await_count == 1

    async def test__make_api_call__retry__rate_limit__with_header__shared_wait_capped(
        self,
        spotify_oauth: SpotifyOAuthAdapter,
        token_payload: OAuthProviderTokenPayload,
        mock_rate_limiter: mock.AsyncMock,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=f"{spotify_oauth.base_url}/foo/bar",
            method="GET",
            status_code=codes.TOO_MANY_REQUESTS,
            headers={"Retry-After": f"{10**15}"},
        )

        with pytest.raises(ProviderRateLimitExceededError):
            await spotify_oauth.make_api_call(method="GET", endpoint="/foo/bar", token_payload=token_payload)

        mock_rate_limiter.postpone.assert_awaited_once_with(
            RateLimitScope.PROVIDER_SPOTIFY,
            "dummy-client-id",
            RateLimit(hits=20, period=timedelta(seconds=30)),
            timedelta(hours=1),
        )
