from collections.abc import Iterable
from collections.abc import Iterator
from unittest import mock
from unittest.mock import patch

import pytest

from museflow.infrastructure.entrypoints.wiring import Wiring


@pytest.fixture(scope="function", autouse=True)
def patch_wiring(wiring: Wiring) -> Iterator[None]:
    """Points the CLI wiring at the test database, each unit of work block in a savepoint of the test transaction."""
    with patch("museflow.infrastructure.entrypoints.cli.dependencies.wiring", wiring):
        yield


@pytest.fixture
def mock_typer_prompt() -> Iterable[mock.Mock]:
    with mock.patch("typer.prompt") as patched:
        yield patched


@pytest.fixture
def mock_typer_confirm() -> Iterable[mock.Mock]:
    with mock.patch("typer.confirm") as patched:
        yield patched
