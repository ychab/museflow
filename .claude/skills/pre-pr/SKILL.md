---
name: pre-pr
description: Runs the gates (lint, issue numbers in comments, OpenAPI, docs, tests) and the reviewer subagents the diff calls for, fixes what they find, then opens the PR. Use before every PR; a hook refuses `gh pr create` from a HEAD it did not validate, apart from a hotfix of a few lines.
argument-hint: "[issue number]"
---

Take the change from "the code is written" to "the PR is open", with the checks no one may forget. You are the author:
you run this inline, keeping the context of the ticket, and the reviewers run apart, without it.

The issue: $ARGUMENTS (if empty, take it from the branch's commits or the conversation).

## The diff and its reviewers

The base of the PR and the reviewers the diff calls for, by `scripts/route.sh`: a rule, not a judgement. Run every
reviewer it lists, and none it sets aside.

!`"$(git rev-parse --show-toplevel)/.claude/skills/pre-pr/scripts/route.sh"`

## 1. The gates

Run `.claude/skills/pre-pr/scripts/gates.sh` (about 2 minutes): the same checks in the same environment every time,
whatever the shell, so that none is skipped and no exit code is misread. A change limited to `docs/`, `.claude/`
or Markdown files runs only `refs` and `docs`: the script decides, never you. It stops at the first failure and prints the
end of its log: fix, run it again, until `ALL GATES PASSED`. A gate that regenerates a file (`openapi.json`) fails
until the file is committed with the change; the `refs` gate flags an issue number, in a comment or a docstring,
that is not an open issue (see the comments rule of `AGENTS.md`). After 3 failed attempts on one failure, follow the
Dead End Protocol of `tests/AGENTS.md`.

Deprecation warnings of the tests don't fail the gates: they are listed under `DEPRECATIONS:`. Handle each one,
whether or not the change caused it, as the dependency updates merge alone and nobody else reads them: fix it in a
commit of its own, then run the gates and `scripts/route.sh` again (the fix may call for another reviewer), or, when it
does not fit in this PR, open an issue (check that none exists).

## 2. The reviews, in parallel

Launch every reviewer listed above in **one message**, one Agent call each (`subagent_type` = the reviewer's name), so
that they run at the same time. Each one starts cold, without this conversation: its prompt gives

- the base of the PR and its files, as listed above;
- the issue number, and what the change sets out to do in two sentences: the reviewer checks the code against the
  intent, never takes the intent for the result.

Nothing else: no summary of the code, no hint of what to look for. Their eyes are fresh only if you don't lend them
yours.

Note each reviewer's `subagent_tokens` and `duration_ms` from the `<usage>` of its completion notification, reruns
included: the PR reports them, to weigh what the reviews cost against what they find.

## 3. One report, then the fixes

Merge the reports into one table, the most severe first: reviewer, severity, file and line, finding, and what you do
with it. Then:

- fix every `BLOCKER`, `CRITICAL`, `HIGH` and `WARNING`, and the `MEDIUM` free wins;
- an `INFO` is a choice: apply it when it is cheap and right, otherwise say why not in one line;
- a finding you judge wrong is not fixed: say why, with the rule or the code that contradicts it. A reviewer can be
  wrong; the user decides.

Show the user the table and what you did with each finding. When the fixes changed code, run the gates again. Run a
reviewer again only after a fix that reshaped what it reviewed.

## 4. The PR

1. Commit, in a shell that sourced `.claude/scripts/env.sh`: the `openapi` pre-commit hook loads the settings. A
   conventional message (`feat(scope): …`), its body saying what and why, `Closes #N` (or `Part of #N` for one PR of
   several), and the co-author trailer the session gives.
2. Mark the HEAD as validated: `git rev-parse HEAD > "$(git rev-parse --git-dir)/museflow-pre-pr"`, in a call of its
   own, before the one of `gh pr create`: the hook reads the mark before that command runs. A commit after it needs
   the gates and this step again: the hook compares the HEAD.
3. Push, then `gh pr create --base <base without origin/>`. The body:
   - `Closes #N` (or `Part of #N` and where it stands);
   - `## What changes`: the decisions, as a reader of the diff needs them, not a list of files;
   - for a schema change, the upgrade SQL checked against a fresh schema;
   - `## Checks`: the gates passed, then one table row per reviewer run, a rerun on its own row: reviewer, verdict,
     findings (fixed), tokens, duration, and a total of the tokens; a reviewer `route.sh` set aside is named with the
     reason it prints; then what changed after the reviews;
   - the attribution line the session gives.

Never real user data in a PR, a commit or a report: counts, costs and fictional examples only.
