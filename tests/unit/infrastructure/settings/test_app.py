from pydantic import ValidationError

import pytest

from museflow.infrastructure.settings.app import AppSettings


class TestAppSettings:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            pytest.param("", None, id="empty"),
            pytest.param("user@example.com", "user@example.com", id="valid"),
        ],
    )
    def test__cli_default_email(self, monkeypatch: pytest.MonkeyPatch, value: str, expected: str | None) -> None:
        monkeypatch.setenv("MUSEFLOW_CLI_DEFAULT_EMAIL", value)

        settings = AppSettings(_env_file=None)

        assert settings.CLI_DEFAULT_EMAIL == expected

    def test__cli_default_email__invalid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MUSEFLOW_CLI_DEFAULT_EMAIL", "not-an-email")

        with pytest.raises(ValidationError, match="An email address must have an @-sign"):
            AppSettings(_env_file=None)

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            pytest.param("null", None, id="open"),
            pytest.param("[]", frozenset(), id="closed"),
            pytest.param('["User@Example.com"]', frozenset({"user@example.com"}), id="normalized"),
        ],
    )
    def test__registration_allowed_emails(
        self,
        monkeypatch: pytest.MonkeyPatch,
        value: str,
        expected: frozenset[str] | None,
    ) -> None:
        monkeypatch.setenv("MUSEFLOW_REGISTRATION_ALLOWED_EMAILS", value)

        settings = AppSettings(_env_file=None)

        assert settings.REGISTRATION_ALLOWED_EMAILS == expected

    @pytest.mark.parametrize(
        "value",
        ["https://app.example.com", "http://localhost:3000", "http://127.0.0.1:3000"],
        ids=["https", "http_localhost", "http_loopback"],
    )
    def test__web_base_url(self, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
        monkeypatch.setenv("MUSEFLOW_WEB_BASE_URL", value)

        settings = AppSettings(_env_file=None)

        assert str(settings.WEB_BASE_URL).rstrip("/") == value

    def test__web_base_url__http(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MUSEFLOW_WEB_BASE_URL", "http://app.example.com")

        with pytest.raises(ValidationError, match="must use https, except on localhost"):
            AppSettings(_env_file=None)

    @pytest.mark.parametrize(
        "name",
        [
            pytest.param("MUSEFLOW_JWT_SIGNING_KEY", id="jwt"),
            pytest.param("MUSEFLOW_PROVIDER_TOKEN_ENCRYPTION_KEY", id="provider_token"),
        ],
    )
    def test__key__too_short__not_in_error(self, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        monkeypatch.setenv(name, "leaky-short-key")

        with pytest.raises(ValidationError, match="at least 32 items") as exc_info:
            AppSettings(_env_file=None)

        assert "leaky-short-key" not in str(exc_info.value)

    @pytest.mark.parametrize(
        "name",
        [
            pytest.param("MUSEFLOW_JWT_SIGNING_KEY_FALLBACKS", id="jwt"),
            pytest.param("MUSEFLOW_PROVIDER_TOKEN_ENCRYPTION_KEY_FALLBACKS", id="provider_token"),
        ],
    )
    def test__fallback_key__too_short__not_in_error(self, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        monkeypatch.setenv(name, '["leaky-short-key"]')

        with pytest.raises(ValidationError, match="at least 32 items") as exc_info:
            AppSettings(_env_file=None)

        assert "leaky-short-key" not in str(exc_info.value)

    def test__key__unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # What the compose passes when the key is not set
        monkeypatch.setenv("MUSEFLOW_JWT_SIGNING_KEY", "")

        with pytest.raises(ValidationError, match="MUSEFLOW_JWT_SIGNING_KEY|JWT_SIGNING_KEY"):
            AppSettings(_env_file=None)

    def test__jwt_algorithm__asymmetric(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MUSEFLOW_JWT_ALGORITHM", "RS256")

        with pytest.raises(ValidationError, match="JWT_ALGORITHM"):
            AppSettings(_env_file=None)
