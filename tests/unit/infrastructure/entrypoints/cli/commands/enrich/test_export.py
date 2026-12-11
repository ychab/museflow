from collections.abc import Iterable
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner


class TestEnrichExportCommand:
    @pytest.fixture(autouse=True)
    def mock_enrich_export_logic(self) -> Iterable[mock.AsyncMock]:
        target_path = "museflow.infrastructure.entrypoints.cli.commands.enrich.export.enrich_export_logic"
        with mock.patch(target_path, new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__generic_exception(
        self,
        mock_enrich_export_logic: mock.AsyncMock,
        runner: CliRunner,
        tmp_path: Path,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_enrich_export_logic.side_effect = Exception("Boom")

        result = runner.invoke(
            app,
            ["enrich", "export", "--output", str(tmp_path / "out.yaml")],
        )
        assert result.exit_code == 1

        output = clean_typer_text(result.stderr)
        assert "Error: Boom" in output

    def test__nominal(
        self,
        mock_enrich_export_logic: mock.AsyncMock,
        runner: CliRunner,
        tmp_path: Path,
    ) -> None:
        entries: list[dict[str, Any]] = [{"fingerprint": "abc123", "genres": ["rock"], "moods": ["energetic"]}]
        mock_enrich_export_logic.return_value = entries
        output_path = tmp_path / "out.yaml"

        result = runner.invoke(
            app,
            ["enrich", "export", "--output", str(output_path)],
        )
        assert result.exit_code == 0
        assert output_path.exists()
        assert "1" in result.output
