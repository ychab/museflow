#!/usr/bin/env bash
# Prints the remote branch the current one was cut from, the base of its PR: of `origin/main` and the integration
# branches (`origin/feat/*`), the one with the fewest commits up to HEAD.
set -euo pipefail

best=""
best_count=""
for ref in $(git for-each-ref --format='%(refname:short)' refs/remotes/origin/main 'refs/remotes/origin/feat/*'); do
    # The branch itself, once pushed, would win with no commit
    [[ $ref == "origin/$(git branch --show-current)" ]] && continue
    count=$(git rev-list --count "$ref..HEAD")
    if [[ -z $best_count || $count -lt $best_count ]]; then
        best=$ref
        best_count=$count
    fi
done

echo "$best"
