#!/usr/bin/env bash
# Prints the base of the PR, then, for each reviewer the change needs, the changed files it reads. The routing is a
# rule, not a judgement: the same diff always calls the same reviewers. It reads the paths, and for a Python source of
# museflow/, whether its code changed (code_changed.py).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

base=$(.claude/scripts/base.sh)
# Committed since the base, then what is not committed yet
mapfile -t files < <(
    { git diff --name-only "$base"...HEAD; git diff --name-only HEAD; git ls-files --others --exclude-standard; } \
        | sort -u
)

mapfile -t sources < <(for file in "${files[@]}"; do [[ -e $file && $file == museflow/*.py ]] && echo "$file"; done)
declare -A code_changed
if (( ${#sources[@]} )); then
    # Captured rather than read through a pipe: a failed check stops the routing instead of taking every source for
    # unchanged, which would call neither security nor perf
    changed=$(uv run --quiet python -I .claude/skills/pre-pr/scripts/code_changed.py "$base" "${sources[@]}")
    for file in $changed; do
        code_changed[$file]=1
    done
fi

declare -A routed skipped
# Security and perf review behaviour: a source whose code is unchanged (comments, docstrings or layout only) has none
# for them, so it is set aside, and printed, rather than sent
route_behaviour() {
    local reviewer=$1 file=$2
    if [[ $file == museflow/*.py && -z ${code_changed[$file]:-} ]]; then
        skipped[$reviewer]+=" $file"
    else
        routed[$reviewer]+=" $file"
    fi
}

for file in "${files[@]}"; do
    [[ -e $file ]] || continue  # deleted: nothing left to read

    case $file in
        tests/*) routed[test-reviewer]+=" $file" ;;
        docs/* | *.md) routed[docs-reviewer]+=" $file" ;;
        *) routed[code-reviewer]+=" $file" ;;
    esac
    case $file in
        museflow/infrastructure/entrypoints/api/* | museflow/infrastructure/adapters/* | \
            museflow/infrastructure/observability/* | museflow/infrastructure/settings/* | \
            museflow/application/use_cases/user_* | \
            *security* | *auth* | pyproject.toml | uv.lock | docker-compose.yml | conf/* | .claude/hooks/*)
            [[ $file == *.md ]] || route_behaviour security-reviewer "$file" ;;
    esac
    case $file in
        museflow/infrastructure/adapters/*.py | museflow/application/use_cases/*.py | \
            museflow/application/services/*.py | museflow/infrastructure/entrypoints/*.py)
            route_behaviour perf-reviewer "$file" ;;
    esac
done

echo "base: $base"
for reviewer in code-reviewer test-reviewer docs-reviewer security-reviewer perf-reviewer; do
    [[ -n ${routed[$reviewer]:-} ]] && echo "$reviewer:${routed[$reviewer]}"
done
for reviewer in security-reviewer perf-reviewer; do
    [[ -n ${skipped[$reviewer]:-} ]] && echo "not for $reviewer, code unchanged:${skipped[$reviewer]}"
done
exit 0
