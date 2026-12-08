"""Flags the `#N` of the comments and docstrings of museflow/ and tests/ that are not an open issue.

A closed issue, a PR or a typo is a number no reader opens to understand a line: its reason belongs in words. Only an
open issue that will change the code keeps its number. Strings of the code (an HTML colour such as `#020617`) are left
alone: only comments and bare string statements (docstrings) are read.
"""

import ast
import io
import json
import re
import subprocess
import sys
import tokenize
from pathlib import Path
from typing import Final

ROOTS: Final[tuple[Path, ...]] = (Path("museflow"), Path("tests"))
REF: Final[re.Pattern[str]] = re.compile(r"(?<![\w&])#([1-9]\d*)\b")


def main() -> int:
    refs = [ref for root in ROOTS for path in sorted(root.rglob("*.py")) for ref in _find_refs(path)]
    if not refs:
        print("No issue reference in the comments")
        return 0

    open_issues = _get_open_issues()
    stale = [(location, number) for location, number in refs if number not in open_issues]

    for location, number in stale:
        print(f"{location}: #{number} is not an open issue: say its reason in words")

    if stale:
        return 1

    print(f"{len(refs)} issue reference(s), all open")
    return 0


def _find_refs(path: Path) -> list[tuple[str, int]]:
    source = path.read_text()
    refs: list[tuple[str, int]] = []

    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            refs += [(f"{path}:{token.start[0]}", int(match[1])) for match in REF.finditer(token.string)]

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for match in REF.finditer(node.value.value):
                line = node.value.lineno + node.value.value.count("\n", 0, match.start())
                refs.append((f"{path}:{line}", int(match[1])))

    return refs


def _get_open_issues() -> set[int]:
    # Fails the gate rather than passing it when GitHub can't be reached: an unchecked reference is not a clean one;
    # gh's own error goes to stderr, into the log of the gate
    output = subprocess.run(
        ["gh", "issue", "list", "--state", "open", "--limit", "1000", "--json", "number"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    ).stdout
    return {issue["number"] for issue in json.loads(output)}


if __name__ == "__main__":
    sys.exit(main())
