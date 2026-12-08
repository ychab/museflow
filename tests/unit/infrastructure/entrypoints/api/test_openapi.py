from museflow.infrastructure.entrypoints.api.main import app
from museflow.infrastructure.entrypoints.api.openapi import OPENAPI_FILE
from museflow.infrastructure.entrypoints.api.openapi import dump_openapi


class TestOpenapi:
    def test__openapi_file__up_to_date(self) -> None:
        assert OPENAPI_FILE.read_text(encoding="utf-8") == dump_openapi(), "openapi.json is stale: run `make openapi`"

    def test__openapi__authenticated_routes__declare_401_and_403(self) -> None:
        paths = app.openapi()["paths"]

        for path, operations in paths.items():
            for method, operation in operations.items():
                if "security" in operation:
                    assert {"401", "403"} <= operation["responses"].keys(), f"{method.upper()} {path}"
