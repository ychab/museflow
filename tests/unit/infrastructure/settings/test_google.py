from pydantic import ValidationError

import pytest

from museflow.infrastructure.settings.google import GoogleSettings


class TestGoogleSettings:
    def test__client_secret__out_of_the_repr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "leaky-secret")

        settings = GoogleSettings(_env_file=None)

        assert settings.CLIENT_SECRET is not None
        assert "leaky-secret" not in repr(settings)

    def test__client_id__empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GOOGLE_CLIENT_ID", "")
        monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")

        settings = GoogleSettings(_env_file=None)

        assert settings.CLIENT_ID is None
        assert settings.CLIENT_SECRET is None

    def test__client_secret__missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GOOGLE_CLIENT_ID", "dummy-google-client-id")
        monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")

        with pytest.raises(ValidationError, match="GOOGLE_CLIENT_ID needs GOOGLE_CLIENT_SECRET"):
            GoogleSettings(_env_file=None)

    @pytest.mark.parametrize(
        "endpoint", ["https://google.example.com/token", "http://localhost:8080/token", "http://wiremock:8080/token"]
    )
    def test__token_endpoint__accepted(self, endpoint: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GOOGLE_TOKEN_ENDPOINT", endpoint)

        assert str(GoogleSettings(_env_file=None).TOKEN_ENDPOINT) == endpoint

    def test__token_endpoint__http_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GOOGLE_TOKEN_ENDPOINT", "http://google.example.com/token")

        with pytest.raises(ValidationError, match="GOOGLE_TOKEN_ENDPOINT must use https"):
            GoogleSettings(_env_file=None)
