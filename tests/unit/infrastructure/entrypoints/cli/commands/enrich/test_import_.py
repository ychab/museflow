from collections.abc import Iterable
from pathlib import Path
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.application.use_cases.track_enrichment_import import ImportEnrichmentResult
from museflow.infrastructure.entrypoints.cli.commands.enrich.import_ import enrich_import_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.factories.entities.track import TrackFactory
from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner


class TestEnrichImportCommand:
    @pytest.fixture(autouse=True)
    def mock_enrich_import_logic(self) -> Iterable[mock.AsyncMock]:
        target_path = "museflow.infrastructure.entrypoints.cli.commands.enrich.import_.enrich_import_logic"
        with mock.patch(target_path, new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__file_not_found(
        self,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(
            app,
            ["enrich", "import", "--input", "/nonexistent/path/enrichments.yaml"],
        )
        assert result.exit_code == 1

        output = clean_typer_text(result.stderr)
        assert "File not found" in output

    def test__yaml_parse_error(
        self,
        runner: CliRunner,
        tmp_path: Path,
        clean_typer_text: TextCleaner,
    ) -> None:
        bad_yaml = tmp_path / "bad.yaml"
        bad_yaml.write_text("key: [unclosed\n")

        result = runner.invoke(
            app,
            ["enrich", "import", "--input", str(bad_yaml)],
        )
        assert result.exit_code == 1

        output = clean_typer_text(result.stderr)
        assert "Invalid YAML" in output

    def test__generic_exception(
        self,
        mock_enrich_import_logic: mock.AsyncMock,
        runner: CliRunner,
        tmp_path: Path,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_enrich_import_logic.side_effect = Exception("Boom")
        valid_yaml = tmp_path / "enrichments.yaml"
        valid_yaml.write_text("- fingerprint: abc\n  genres: [rock]\n  moods: []\n")

        result = runner.invoke(
            app,
            ["enrich", "import", "--input", str(valid_yaml)],
        )
        assert result.exit_code == 1

        output = clean_typer_text(result.stderr)
        assert "Error: Boom" in output

    def test__nominal(
        self,
        mock_enrich_import_logic: mock.AsyncMock,
        runner: CliRunner,
        tmp_path: Path,
    ) -> None:
        mock_enrich_import_logic.return_value = ImportEnrichmentResult(imported_count=3, not_found_count=1)
        valid_yaml = tmp_path / "enrichments.yaml"
        valid_yaml.write_text("- fingerprint: abc\n  genres: [rock]\n  moods: []\n")

        result = runner.invoke(
            app,
            ["enrich", "import", "--input", str(valid_yaml)],
        )
        assert result.exit_code == 0
        assert "3" in result.output
        assert "1" in result.output


@pytest.mark.usefixtures(
    "mock_wiring",
    "mock_track_repository",
)
class TestEnrichImportLogic:
    TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.enrich.import_"

    async def test__non_list_genres_and_moods__silently_dropped(
        self,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        fingerprint = "test-fingerprint-xyz"
        mock_track_repository.get_catalog.return_value = [
            TrackFactory.build(fingerprint=fingerprint, genres=[], moods=[])
        ]

        result = await enrich_import_logic(
            data=[{"fingerprint": fingerprint, "genres": "not-a-list", "moods": "not-a-list"}],
        )

        assert result.imported_count == 1
        updated_track = mock_track_repository.bulk_update.call_args.args[0][0]
        assert updated_track.genres == []
        assert updated_track.moods == []
