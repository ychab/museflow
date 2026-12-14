from collections.abc import Iterator
from unittest import mock

import pytest

from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.config.settings.database import database_settings
from museflow.infrastructure.resources.postgresql import create_engine_from_settings


class TestCreateEngineFromSettings:
    @pytest.fixture
    def mock_sqlalchemy_instrumentor(self) -> Iterator[mock.Mock]:
        with mock.patch("museflow.infrastructure.resources.postgresql.SQLAlchemyInstrumentor") as patched:
            yield patched

    def test__telemetry__enabled(
        self,
        monkeypatch: pytest.MonkeyPatch,
        mock_sqlalchemy_instrumentor: mock.Mock,
    ) -> None:
        monkeypatch.setattr(app_settings, "TELEMETRY_ENABLED", True)

        engine = create_engine_from_settings()

        mock_sqlalchemy_instrumentor.return_value.instrument.assert_called_once_with(engine=engine.sync_engine)

    def test__missing_database_uri(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(database_settings, "URI", None)

        with pytest.raises(RuntimeError, match="DATABASE_ env vars"):
            create_engine_from_settings()
