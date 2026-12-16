import pytest

from museflow.infrastructure.resources.s3 import create_s3_store_from_settings
from museflow.infrastructure.settings.s3 import s3_settings


class TestCreateS3StoreFromSettings:
    @pytest.mark.parametrize("name", ["ENDPOINT", "BUCKET", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY"])
    def test__missing_setting(self, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(s3_settings, name, None)

        with pytest.raises(RuntimeError, match="MUSEFLOW_FILE_STORAGE=s3 needs"):
            create_s3_store_from_settings()
