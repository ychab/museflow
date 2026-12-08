"""Prints the Python files, among those given, whose code differs from the merge base of the PR.

Comments, docstrings and layout are not code: a file where only they changed leaves the reviewers of behaviour
(security, perf) nothing to read. A file the merge base does not hold is new, so changed.

Usage: code_changed.py <base ref> <file>...
"""

import ast
import subprocess
import sys
from pathlib import Path

DocstringOwner = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def main() -> int:
    base, *files = sys.argv[1:]
    merge_base = _run_git("merge-base", base, "HEAD").strip()

    for file in files:
        if _is_changed(file, merge_base):
            print(file)

    return 0


def _is_changed(file: str, merge_base: str) -> bool:
    try:
        before = _run_git("show", f"{merge_base}:{file}")
    except subprocess.CalledProcessError:
        return True

    return _dump_code(before) != _dump_code(Path(file).read_text())


def _dump_code(source: str) -> str:
    tree = ast.parse(source)

    for node in ast.walk(tree):
        if isinstance(node, DocstringOwner) and _has_docstring(node.body):
            # A body of a docstring alone would be left empty: `pass` keeps it the same on both sides
            node.body = node.body[1:] or [ast.Pass()]

    return ast.dump(tree, include_attributes=False)


def _has_docstring(body: list[ast.stmt]) -> bool:
    first = body[0] if body else None
    return isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str)


def _run_git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True
    ).stdout


if __name__ == "__main__":
    sys.exit(main())
