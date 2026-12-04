#!/usr/bin/env bash
# PreToolUse hook on Bash: a PR opens (`gh pr create`, or its alias `gh pr new`) only from a HEAD that /pre-pr
# validated, with nothing left uncommitted. A hotfix of a few lines passes without it. Exit code 2 blocks the call,
# its stderr telling the agent why; any other failure would let it through, so every error blocks.
#
# Accepted risk: a guard against forgetting, not against bypassing. The marker is a file the agent writes, and a PR
# opened another way (`gh api`, the web) is not seen.
set -uo pipefail

block() {
    echo "Blocked: $1" >&2
    exit 2
}
trap 'block "the pre-PR gate failed at line $LINENO; fix the hook or run /pre-pr"' ERR

input=$(cat)
command=$(jq -r '.tool_input.command // empty' <<<"$input")

# A subcommand that opens a PR, not a mention of one in an echo, a grep or a commit message
opens_pr=false
while IFS= read -r part; do
    if [[ $part =~ ^[[:space:]]*gh[[:space:]]+pr[[:space:]]+(create|new)([[:space:]]|$) ]]; then
        opens_pr=true
    fi
done < <(sed -E 's/(&&|\|\||;|\|)/\n/g' <<<"$command")
[[ $opens_pr == true ]] || exit 0

# Where the command runs: a worktree has its own HEAD
cd "$(jq -r '.cwd // empty' <<<"$input")" 2>/dev/null || cd "$CLAUDE_PROJECT_DIR"

marker="$(git rev-parse --git-dir)/museflow-pre-pr"
if [[ -f $marker && $(cat "$marker") == "$(git rev-parse HEAD)" && -z $(git status --porcelain) ]]; then
    exit 0
fi

base=$("$CLAUDE_PROJECT_DIR/.claude/skills/pre-pr/scripts/base.sh")
[[ -n $base ]] || block "no base branch found (origin/main or origin/feat/*): fetch, then run /pre-pr"

# Small enough to read at a glance: a review would cost more than it finds. A binary file is never a hotfix.
max_hotfix_lines=20
changed=$(git diff --numstat "$base"...HEAD | awk '{ total += ($1 == "-") ? 1000 : $1 + $2 } END { print total + 0 }')
if [[ $changed -le $max_hotfix_lines && -z $(git status --porcelain) ]]; then
    exit 0
fi

block "run /pre-pr before opening this PR ($changed lines changed since $base, HEAD not validated or changes not\
 committed). /pre-pr runs the gates and the reviews, then opens the PR itself."
