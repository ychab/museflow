#!/usr/bin/env bash
# The deterministic gates before a PR, in order, stopping at the first failure: lint, the API contract, the docs, then
# the whole test suite. Each gate logs to .git/pre-pr/<gate>.log; a failure prints the end of its log.
set -uo pipefail
cd "$(git rev-parse --show-toplevel)"

logs="$(git rev-parse --git-dir)/pre-pr"
mkdir -p "$logs"

# The shell of an agent has no direnv
set -a
# shellcheck source=/dev/null
source .envrc
set +a

# The database container may publish another port than .envrc says, when its stack was started with DATABASE_PORT
# set: follow it, or `make up-test` would recreate the container on the other port
if port=$(docker port museflow-db 5432/tcp 2>/dev/null | head -1) && [[ -n $port ]]; then
    export DATABASE_PORT=${port##*:}
fi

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

gate sync uv sync --all-groups --quiet
gate containers make up-test
gate lint make lint
gate openapi openapi_fresh
gate docs make docs-build
gate tests uv run pytest ./tests -n auto --dist=loadgroup -q

echo "ALL GATES PASSED"
