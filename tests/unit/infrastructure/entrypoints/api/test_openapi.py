from museflow.infrastructure.entrypoints.api.openapi import OPENAPI_FILE
from museflow.infrastructure.entrypoints.api.openapi import dump_openapi


class TestOpenapi:
    def test__openapi_file__up_to_date(self) -> None:
        assert OPENAPI_FILE.read_text(encoding="utf-8") == dump_openapi(), "openapi.json is stale: run `make openapi`"
