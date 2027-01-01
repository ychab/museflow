import logging
from datetime import UTC
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs

from pydantic import HttpUrl

import pytest

from museflow.application.ports.identity import IdentityProviderPort
from museflow.domain.exceptions import IdentityCodeInvalidError
from museflow.domain.exceptions import IdentityProviderUnavailableError
from museflow.domain.value_objects.user import ExternalIdentity
from museflow.infrastructure.entrypoints.wiring import Wiring
from museflow.infrastructure.settings.google import google_settings

from tests.integration.utils.wiremock import WireMockContext


@pytest.mark.wiremock("spotify")
class TestGoogleIdentityProvider:
    @pytest.fixture
    def identity_provider(self, google_token_path: str, wiring: Wiring) -> IdentityProviderPort:
        identity_provider = wiring.build_identity_provider()
        assert identity_provider is not None
        return identity_provider

    @pytest.mark.parametrize(
        "google_claims",
        [{"sub": "1234567890", "email": "Jane.Doe@gmail.com"}],
        indirect=True,
    )
    async def test__exchange_code__nominal(
        self,
        google_token_path: str,
        google_token_stub: None,
        spotify_wiremock: WireMockContext,
        identity_provider: IdentityProviderPort,
    ) -> None:
        identity = await identity_provider.exchange_code(
            code="4/dummy-code",
            code_verifier="dummy-verifier",
            nonce="dummy-nonce-of-the-browser",
            redirect_uri="https://app.example.com/login/google",
        )

        assert identity == ExternalIdentity(
            issuer="https://accounts.google.com",
            subject="1234567890",
            email="jane.doe@gmail.com",
            is_email_authoritative=True,
        )
        [request] = spotify_wiremock.get_requests(google_token_path)
        assert parse_qs(request["body"]) == {
            "grant_type": ["authorization_code"],
            "code": ["4/dummy-code"],
            "code_verifier": ["dummy-verifier"],
            "redirect_uri": ["https://app.example.com/login/google"],
            "client_id": ["dummy-google-client-id"],
            "client_secret": ["dummy-google-client-secret"],
        }

    @pytest.mark.parametrize(
        ("google_claims", "expected"),
        [
            pytest.param({"email": "jane@corp.example", "hd": "corp.example"}, True, id="workspace"),
            pytest.param({"email": "jane@corp.example"}, False, id="third_party"),
            pytest.param({"email": "jane@gmail.com.example"}, False, id="gmail_lookalike"),
            pytest.param(
                {"email": "jane@corp.example", "hd": "corp.example", "email_verified": False}, False, id="unverified"
            ),
        ],
        indirect=["google_claims"],
    )
    async def test__exchange_code__email_authoritative(
        self,
        expected: bool,
        google_token_stub: None,
        identity_provider: IdentityProviderPort,
    ) -> None:
        identity = await identity_provider.exchange_code(
            code="4/dummy-code",
            code_verifier="dummy-verifier",
            nonce="dummy-nonce-of-the-browser",
            redirect_uri="https://app.example.com/login/google",
        )

        assert identity.is_email_authoritative is expected

    @pytest.mark.parametrize("google_claims", [{"iss": "accounts.google.com"}], indirect=True)
    async def test__exchange_code__issuer_without_scheme__same_identity(
        self,
        google_token_stub: None,
        identity_provider: IdentityProviderPort,
    ) -> None:
        identity = await identity_provider.exchange_code(
            code="4/dummy-code",
            code_verifier="dummy-verifier",
            nonce="dummy-nonce-of-the-browser",
            redirect_uri="https://app.example.com/login/google",
        )

        assert identity.issuer == "https://accounts.google.com"

    @pytest.mark.parametrize(
        "google_claims",
        [
            pytest.param({"aud": "another-client-id"}, id="audience"),
            pytest.param({"iss": "https://accounts.example.com"}, id="issuer"),
            pytest.param({"exp": datetime(2026, 1, 1, tzinfo=UTC)}, id="expired"),
            pytest.param({"nonce": "nonce-of-another-login"}, id="nonce"),
            pytest.param({"nonce": None}, id="nonce_missing"),
            pytest.param({"email": None}, id="email_missing"),
        ],
        indirect=True,
    )
    async def test__exchange_code__id_token_invalid(
        self,
        google_claims: dict[str, Any],
        google_token_stub: None,
        identity_provider: IdentityProviderPort,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        with caplog.at_level(logging.WARNING), pytest.raises(IdentityCodeInvalidError):
            await identity_provider.exchange_code(
                code="4/dummy-code",
                code_verifier="dummy-verifier",
                nonce="dummy-nonce-of-the-browser",
                redirect_uri="https://app.example.com/login/google",
            )

        assert "Google login refused" in caplog.text
        assert google_claims["sub"] not in caplog.text

    async def test__exchange_code__code_refused(
        self,
        google_token_path: str,
        spotify_wiremock: WireMockContext,
        identity_provider: IdentityProviderPort,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="POST",
            url_path=google_token_path,
            status=400,
            json_body={"error": "invalid_grant", "error_description": "Malformed auth code."},
        )

        with pytest.raises(IdentityCodeInvalidError):
            await identity_provider.exchange_code(
                code="4/dummy-code",
                code_verifier="dummy-verifier",
                nonce="dummy-nonce-of-the-browser",
                redirect_uri="https://app.example.com/login/google",
            )

    @pytest.mark.parametrize(
        ("status", "error"),
        [(400, "redirect_uri_mismatch"), (401, "invalid_client"), (503, "backend_error")],
    )
    async def test__exchange_code__google_fails(
        self,
        status: int,
        error: str,
        google_token_path: str,
        spotify_wiremock: WireMockContext,
        identity_provider: IdentityProviderPort,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="POST", url_path=google_token_path, status=status, json_body={"error": error}
        )

        with caplog.at_level(logging.ERROR), pytest.raises(IdentityProviderUnavailableError):
            await identity_provider.exchange_code(
                code="4/dummy-code",
                code_verifier="dummy-verifier",
                nonce="dummy-nonce-of-the-browser",
                redirect_uri="https://app.example.com/login/google",
            )

        assert f"HTTP {status}" in caplog.text
        assert error in caplog.text


class TestGoogleIdentityProviderUnreachable:
    async def test__exchange_code(self, wiring: Wiring, monkeypatch: pytest.MonkeyPatch) -> None:
        # The discard port: nothing listens there
        monkeypatch.setattr(google_settings, "TOKEN_ENDPOINT", HttpUrl("http://127.0.0.1:9/token"))
        identity_provider = wiring.build_identity_provider()
        assert identity_provider is not None

        with pytest.raises(IdentityProviderUnavailableError):
            await identity_provider.exchange_code(
                code="4/dummy-code",
                code_verifier="dummy-verifier",
                nonce="dummy-nonce-of-the-browser",
                redirect_uri="https://app.example.com/login/google",
            )
