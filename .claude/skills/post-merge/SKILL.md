---
name: post-merge
description: Cleans up after the user merged the PR of the current branch - back on its base, pulled, the branch deleted, the issues it closes closed (GitHub reads `Closes #N` only on the default branch), the stacked branches pointed out. Use when the user says a PR is merged.
---

Run `.claude/skills/post-merge/scripts/post_merge.sh`. It refuses when the PR is not merged or the tree is not clean:
tell the user why rather than forcing it.

What it does not do, and you do after:

- **A PR of several** (`Part of #N`) closes nothing: the issue stays open until its last PR, then close it by hand
  with `gh issue close N --comment "Done in #<PRs>."`.
- **A branch it lists as behind** was stacked on the merged one: rebase it with
  `git rebase --onto origin/<base> <last commit of the merged branch> <branch>`, then check the tree matches what was
  validated (`git diff <old head> <branch>` empty). Its push needs `--force-with-lease`, which the auto mode refuses
  to the agent: give the user the command, its old SHA in the lease.
- **The memory** of the epic or the project: record the merge, the next ticket, and any decision the PR settled.

Then name the next ticket in the order the user set, and wait for the go before designing it.
