from pathlib import Path

import pytest
import typer

from museflow.infrastructure.entrypoints.cli.utils.files import read_yaml
from museflow.infrastructure.entrypoints.cli.utils.files import write_yaml


class TestReadYaml:
    def test__too_large(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        path = tmp_path / "ratings.yaml"
        with path.open("wb") as file:
            file.truncate(50 * 1024 * 1024 + 1)  # sparse: the size without the writes

        with pytest.raises(typer.Exit):
            read_yaml(path)

        assert "File over 50 MB" in capsys.readouterr().err

    def test__alias(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        path = tmp_path / "ratings.yaml"
        path.write_text("a: &x [1, 2]\nb: [*x, *x]\n", encoding="utf-8")

        with pytest.raises(typer.Exit):
            read_yaml(path)

        assert "aliases are not allowed" in capsys.readouterr().err

    @pytest.mark.parametrize("char", [r"\0", r"\ud800"], ids=["nul", "lone_surrogate"])
    def test__unstorable_text(self, tmp_path: Path, capsys: pytest.CaptureFixture[str], char: str) -> None:
        path = tmp_path / "ratings.yaml"
        path.write_text(f'- name: "a{char}b"\n', encoding="utf-8")

        with pytest.raises(typer.Exit):
            read_yaml(path)

        error = capsys.readouterr().err
        assert "a text holds a NUL or a broken character" in error
        assert "line 1, column 9" in error

    def test__binary(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        path = tmp_path / "ratings.yaml"
        path.write_text('name: !!binary "YQBi"\n', encoding="utf-8")

        with pytest.raises(typer.Exit):
            read_yaml(path)

        assert "binary values are not allowed" in capsys.readouterr().err


class TestWriteYaml:
    def test__shared_object__read_back(self, tmp_path: Path) -> None:
        path = tmp_path / "ratings.yaml"
        links = [{"provider": "spotify", "provider_id": "abc"}]

        write_yaml(path, [{"provider_links": links}, {"provider_links": links}])

        assert read_yaml(path) == [{"provider_links": links}, {"provider_links": links}]
