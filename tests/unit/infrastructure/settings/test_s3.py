from pydantic import ValidationError

import pytest

from museflow.infrastructure.settings.s3 import S3Settings


class TestS3Settings:
    def test__endpoint__not_https(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("S3_ENDPOINT", "http://leaky-account.example.com")
        monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "leaky-key")

        with pytest.raises(ValidationError, match="must use https") as exc_info:
            S3Settings(_env_file=None)

        assert "leaky" not in str(exc_info.value)
