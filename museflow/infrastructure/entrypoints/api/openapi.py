"""Writes the API contract (`openapi.json`) that the web client generates its types from: `make openapi`."""

import json
from pathlib import Path
from typing import Final

from museflow import BASE_DIR
from museflow.infrastructure.entrypoints.api.main import app

# At the root of the repository: the web client fetches it from GitHub at the commit it pins
OPENAPI_FILE: Final[Path] = BASE_DIR / "openapi.json"


def dump_openapi() -> str:
    # The routes' order kept, a final newline for the end-of-file hook: the file only changes when the API does
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    OPENAPI_FILE.write_text(dump_openapi(), encoding="utf-8")
