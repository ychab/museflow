from pathlib import Path
from typing import Any
from typing import Final

import typer
import yaml

from museflow.domain.utils.text import has_unstorable_chars

# Far above any export (a library of 20k rated tracks takes a few MB): the file is read whole before it is validated
_YAML_FILE_MAX_SIZE_MB: Final[int] = 50


def read_yaml(path: Path) -> Any:
    """Loads a YAML file, exiting the command with an error message when it is missing, too large or invalid."""
    max_size = _YAML_FILE_MAX_SIZE_MB * 1024 * 1024
    try:
        # Read up to the cap rather than trusting the size on disk, which a pipe or a device reports as 0
        with path.open("rb") as file:
            content = file.read(max_size + 1)

        if len(content) > max_size:
            typer.secho(f"Error: File over {_YAML_FILE_MAX_SIZE_MB} MB: {path}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

        data = yaml.load(content, Loader=_StrictLoader)  # noqa: S506 - a SafeLoader
    except FileNotFoundError:
        typer.secho(f"Error: File not found: {path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from None
    except yaml.YAMLError as e:
        typer.secho(f"Error: Invalid YAML file: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    return data


def write_yaml(path: Path, data: Any) -> None:
    with path.open("w", encoding="utf-8") as file:
        yaml.dump(data, file, Dumper=_NoAliasDumper, allow_unicode=True, sort_keys=False)


class _StrictLoader(yaml.SafeLoader):
    # An alias repeats a node without repeating its text: nested ones make a small file a huge object to validate
    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node | None:
        if self.check_event(yaml.AliasEvent):
            mark = self.peek_event().start_mark  # type: ignore[no-untyped-call]
            raise yaml.composer.ComposerError(None, None, "aliases are not allowed", mark)
        return super().compose_node(parent, index)

    # The file itself holds none, as YAML refuses them: only an escape ("\0") writes one
    def construct_scalar(self, node: yaml.ScalarNode | yaml.MappingNode) -> Any:
        # Our exports hold no bytes, whose text would escape the check below once validated as a `str`
        if node.tag == "tag:yaml.org,2002:binary":
            raise yaml.constructor.ConstructorError(None, None, "binary values are not allowed", node.start_mark)

        value = super().construct_scalar(node)
        if has_unstorable_chars(value):
            raise yaml.constructor.ConstructorError(
                None, None, "a text holds a NUL or a broken character", node.start_mark
            )

        return value


class _NoAliasDumper(yaml.SafeDumper):
    # An object written twice is written out each time, so that the file reads back
    def ignore_aliases(self, data: Any) -> bool:
        return True
