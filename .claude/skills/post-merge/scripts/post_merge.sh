#!/usr/bin/env bash
# After the PR of the current branch is merged: the issues it closes closed, back on its base, up to date, the branch
# deleted. A PR merged into an integration branch closes nothing on GitHub: only the default branch reads `Closes #N`.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

branch=$(git branch --show-current)
read -r number state base < <(
    gh pr view "$branch" --json number,state,baseRefName -q '"\(.number) \(.state) \(.baseRefName)"'
)
[[ $state == MERGED ]] || { echo "PR #$number of $branch is $state, not merged: nothing done"; exit 1; }
[[ -z $(git status --porcelain) ]] || { echo "Uncommitted changes on $branch: nothing done"; exit 1; }

# The remote side first: should GitHub fail, the branch is still there to run this again from
body=$(gh pr view "$number" --json body -q .body)
# A PR without `Closes #N` (one of several) finds no issue: grep fails, which pipefail would turn into an exit
issues=$(grep -oiE '^(closes|fixes|resolves) #[0-9]+' <<<"$body" | grep -oE '[0-9]+' || true)
for issue in $issues; do
    if [[ $(gh issue view "$issue" --json state -q .state) == OPEN ]]; then
        gh issue close "$issue" --comment "Done in #$number."
        echo "Issue #$issue closed"
    fi
done

git fetch -q --prune origin
git checkout -q "$base"
git pull -q --rebase
# Merged by rebase, its commits got new SHAs: git can't see it merged, hence -D
git branch -D "$branch"
echo "On $base at $(git log --oneline -1), $branch deleted"

# A branch stacked on the merged one still carries its old commits: rebase it, then force-push (the user's call)
for other in $(git for-each-ref --format='%(refname:short)' refs/heads/); do
    # The long-lived branches follow their own merges
    [[ $other == main || $other == feat/* ]] && continue
    if ! git merge-base --is-ancestor "origin/$base" "$other"; then
        echo "Behind $base: $other (rebase it if it was stacked on $branch)"
    fi
done
