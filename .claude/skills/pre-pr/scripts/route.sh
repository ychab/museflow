#!/usr/bin/env bash
# Prints the base of the PR, then, for each reviewer the change needs, the changed files it reads. The routing is a
# rule, not a judgement: the same diff always calls the same reviewers.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

base=$("$(dirname "$0")/base.sh")
# Committed since the base, then what is not committed yet
mapfile -t files < <(
    { git diff --name-only "$base"...HEAD; git diff --name-only HEAD; git ls-files --others --exclude-standard; } \
        | sort -u
)

declare -A routed
for file in "${files[@]}"; do
    [[ -e $file ]] || continue  # deleted: nothing left to read

    case $file in
        tests/*) routed[test-reviewer]+=" $file" ;;
        docs/* | *.md) routed[docs-reviewer]+=" $file" ;;
        *) routed[code-reviewer]+=" $file" ;;
    esac
    case $file in
        museflow/infrastructure/entrypoints/api/* | museflow/infrastructure/adapters/* | \
            museflow/infrastructure/config/* | museflow/application/use_cases/user_* | \
            *security* | *auth* | pyproject.toml | uv.lock | docker-compose.yml | conf/* | .claude/hooks/*)
            [[ $file == *.md ]] || routed[security-reviewer]+=" $file" ;;
    esac
    case $file in
        museflow/infrastructure/adapters/*.py | museflow/application/use_cases/*.py | \
            museflow/application/services/*.py | museflow/infrastructure/entrypoints/*.py)
            routed[perf-reviewer]+=" $file" ;;
    esac
done

echo "base: $base"
for reviewer in code-reviewer test-reviewer docs-reviewer security-reviewer perf-reviewer; do
    [[ -n ${routed[$reviewer]:-} ]] && echo "$reviewer:${routed[$reviewer]}"
done
exit 0
