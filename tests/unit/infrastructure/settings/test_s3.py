from pydantic import ValidationError

import pytest

from museflow.infrastructure.settings.s3 import S3Settings


class TestS3Settings:
    def test__endpoint__not_https(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("S3_ENDPOINT", "http://s3.example.com")

        with pytest.raises(ValidationError, match="must use https"):
            S3Settings(_env_file=None)

    def test__secret__masked(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "leaky-key")

        assert "leaky-key" not in repr(S3Settings(_env_file=None))
