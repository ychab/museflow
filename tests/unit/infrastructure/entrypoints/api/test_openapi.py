import json
import re

from museflow import BASE_DIR
from museflow.infrastructure.entrypoints.api.const import HISTORY_ARCHIVE_MAX_SIZE_MB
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

    def test__openapi__validation_error__problem_details(self) -> None:
        schema = app.openapi()

        assert "HTTPValidationError" not in json.dumps(schema)

    def test__openapi__operation_ids__route_names(self) -> None:
        paths = app.openapi()["paths"]

        # The route named by the operation ID builds the operation's path
        for path, operations in paths.items():
            path_params = {name: f"{{{name}}}" for name in re.findall(r"{(\w+)}", path)}
            for method, operation in operations.items():
                assert app.url_path_for(operation["operationId"], **path_params) == path, f"{method.upper()} {path}"

    def test__openapi__schema_names__readable(self) -> None:
        schema_names = app.openapi()["components"]["schemas"].keys()

        # A model, or a generic of one model: `PageResponse_TrackResponse_`
        for name in schema_names:
            assert re.fullmatch(r"[A-Za-z]+(_[A-Za-z]+_)?", name), name

    def test__history_archive_max_size__proxy_in_step(self) -> None:
        proxy_conf = (BASE_DIR / "conf" / "docker" / "nginx" / "default.conf").read_text(encoding="utf-8")

        assert f"client_max_body_size {HISTORY_ARCHIVE_MAX_SIZE_MB}m;" in proxy_conf
