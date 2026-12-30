#!/usr/bin/env bash
# The deterministic gates before a PR, in order, stopping at the first failure: lint, the issue numbers of the
# comments, the API contract, the docs, then the whole test suite. Each gate logs to .git/pre-pr/<gate>.log; a failure
# prints the end of its log. The deprecation warnings of the tests are listed without failing. A change of docs/,
# .claude/ or Markdown files only runs `refs` and `docs`, the same rule as the `changes` job of ci.yml.
set -uo pipefail
cd "$(git rev-parse --show-toplevel)"

logs="$(git rev-parse --git-dir)/pre-pr"
mkdir -p "$logs"

# shellcheck source=/dev/null
source .claude/scripts/env.sh

gate() {
    local name=$1
    shift

    "$@" >"$logs/$name.log" 2>&1
    local code=$?

    if [[ $code -eq 0 ]]; then
        echo "PASS $name"
        return 0
    fi

    echo "FAIL $name (exit code $code), end of $logs/$name.log:"
    tail -n 40 "$logs/$name.log"
    exit 1
}

openapi_fresh() {
    local before
    before=$(git hash-object openapi.json)
    make openapi || return 1
    # A contract the change made stale is regenerated: it fails the gate until committed with the change
    [[ $(git hash-object openapi.json) == "$before" ]] || { echo "openapi.json regenerated: commit it"; return 1; }
}

# Committed since the base, not committed yet, or untracked. An error answers no: every gate runs
skip_tests() {
    local base others
    local -a code=(. ':!docs' ':!.claude' ':!*.md')
    base=$(.claude/scripts/base.sh) && [[ -n $base ]] || return 1
    git diff --quiet "$base"...HEAD -- "${code[@]}" || return 1
    git diff --quiet HEAD -- "${code[@]}" || return 1
    others=$(git ls-files --others --exclude-standard -- "${code[@]}") && [[ -z $others ]]
}

gate sync uv sync --all-groups --quiet

if skip_tests; then
    gate refs uv run python -I .claude/skills/pre-pr/scripts/issue_refs.py
    gate docs make docs-build
    echo "SKIPPED containers, lint, openapi, tests: only docs/, .claude/ or Markdown files changed"
    echo "ALL GATES PASSED"
    exit 0
fi

gate containers make up-test
gate lint make lint
gate refs uv run python -I .claude/skills/pre-pr/scripts/issue_refs.py
gate openapi openapi_fresh
gate docs make docs-build
gate tests uv run pytest ./tests -n auto --dist=loadgroup -q

# Listed, not failed: a failing check would block the dependency updates that merge automatically
deprecations=$(grep -E ': [A-Za-z0-9_]*Deprecat[A-Za-z0-9_]*: ' "$logs/tests.log" | sed 's/^ *//' | sort -u)
[[ -z $deprecations ]] || printf 'DEPRECATIONS:\n%s\n' "$deprecations"

echo "ALL GATES PASSED"
