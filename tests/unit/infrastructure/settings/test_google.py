from pydantic import ValidationError

import pytest

from museflow.infrastructure.settings.google import GoogleSettings


class TestGoogleSettings:
    def test__client_secret__out_of_the_repr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "leaky-secret")

        assert "leaky-secret" not in repr(GoogleSettings(_env_file=None))

    def test__client_id__empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GOOGLE_CLIENT_ID", "")
        monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")

        settings = GoogleSettings(_env_file=None)

        assert settings.CLIENT_ID is None
        assert settings.CLIENT_SECRET is None

    def test__client_secret__missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")

        with pytest.raises(ValidationError, match="GOOGLE_CLIENT_ID needs GOOGLE_CLIENT_SECRET"):
            GoogleSettings(_env_file=None)
