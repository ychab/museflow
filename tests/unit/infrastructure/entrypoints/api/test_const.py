from museflow import BASE_DIR
from museflow.infrastructure.entrypoints.api.const import HISTORY_ARCHIVE_MAX_SIZE_MB


class TestConst:
    def test__history_archive_max_size__proxy_in_step(self) -> None:
        proxy_conf = (BASE_DIR / "conf" / "docker" / "nginx" / "default.conf").read_text(encoding="utf-8")

        assert f"client_max_body_size {HISTORY_ARCHIVE_MAX_SIZE_MB}m;" in proxy_conf
