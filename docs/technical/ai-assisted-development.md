# AI-assisted development

This page documents how AI tooling was introduced into the project, in the order it happened, with commit hashes so each statement can be checked with `git show`. The short version: **the reference code and the written standards came first; the agent came second and was asked to follow them.** The human remains the decision-maker and reviews every diff.

## The premise

The proof-of-concept that preceded the repository was written by hand, with occasional help from a chat LLM. The first commit of this repository that matters is the baseline `16c9ce7` (2026-02-25). It already contained the full hexagonal layout (`domain`, `application`, `infrastructure`), a generic OAuth flow, a Spotify client, FastAPI and Typer entrypoints, 238 tests, and CI with Codecov.

Its `ROADMAP.txt` ended with an "AI agents" item (`git show 16c9ce7:ROADMAP.txt`):

> Once the project is stable, try to auto-generate the agents scripts

The order is the point. A coding agent is most useful, and least damaging, on a codebase where the architecture, naming and testing rules already exist and are demonstrated by working code. Writing that base by hand first meant the agent's job was to extend a solid pattern, not to invent one.

## Timeline

```mermaid
timeline
    title From hand-written baseline to agent workflow
    2026-02-25 : Baseline 16c9ce7 (238 tests)
               : CONVENTIONS.md 03f69ef, six minutes later
    2026-02-27 : AI-written docstrings eb9f876
    2026-03-07 : repomix to pack code for chat LLMs 2ecbef9
    2026-03-20 : CLAUDE.md 2349370 (26 lines)
    2026-03-22 : Six slash commands 97df08c
               : Five agents f14122f
               : Arch and security fix commits follow
    2026-03-24 : Dead End Protocol 0d485f2
    2026-03-29 : Continue and Ollama tried then removed
    2026-04-04 : Feature plans written before code 7c9b9c5
    2026-05-23 : v1.0.0 and conventional commits begin
    2026-06-27 : repomix removed 107aa9d
    2026-07-01 : CLAUDE.md trimmed 86f57eb
    2026-10-24 : Module grouping and English-only rules 7d1746b
    2026-10-30 : AGENTS.md as the single source
               : .claude pruned to two skills and one agent
               : Layering enforced by import-linter, Ruff hook
    2026-12-05 : Layer rules nested next to their code
               : /pre-pr with reviewer subagents and a PR hook
               : Reviewer reports cut to their findings
```

| Step | Commit | Date | What and why |
|---|---|---|---|
| Written conventions | `03f69ef` | 2026-02-25 | `CONVENTIONS.md` added six minutes after the baseline: layer rules, naming, logging, testing |
| AI-written docstrings | `eb9f876` | 2026-02-27 | Docstrings and convention updates generated with an LLM ("Up doc with AI") |
| repomix | `2ecbef9` | 2026-03-07 | Pack the whole repository into one file to paste into a chat LLM. Removed in `107aa9d` (2026-06-27) |
| `CLAUDE.md` | `2349370` | 2026-03-20 | First Claude Code session file: 26 lines |
| Slash commands | `97df08c` | 2026-03-22 | Six commands in `.claude/commands/` |
| Agents | `f14122f` | 2026-03-22 | Five agents in `.claude/agents/`. The same day: `c4c9495`, `44f281e`, `0944340` ("Fix arch review" and follow-ups); later `316a29a` ("Fix security issues") and `2b107f7` ("Arch review") |
| Dead End Protocol | `0d485f2` | 2026-03-24 | A 3-attempt cap on fixing a failing test, then stop and present options A / B / C instead of looping |
| Plans before code | `7c9b9c5`, `6d8c52a` | 2026-04-04, 2026-05-23 | Seven taste-profile plan files (~1,100 lines) and `plan_v2.md` were committed as working documents. The taste-profile plans were deleted in `c95d10b` (2026-04-06, "plan 6 - final with cli command") and `plan_v2.md` at the V2 cleanup (`af43b52`) |
| Instruction diet | `86f57eb` | 2026-07-01 | `CLAUDE.md` cut from 442 to 245 lines (+59 / -223 in the commit), because it is loaded into every session and costs tokens every time |
| Single source | #48 | 2026-10-30 | `CLAUDE.md` (260 lines) and `CONVENTIONS.md` (181 lines, mostly duplicates) replaced by `AGENTS.md` (129 lines, read natively by Claude Code and other agents) and `tests/AGENTS.md` (66 lines, loaded only when working on tests). The always-loaded file went from 16 KB to 8 KB |
| `.claude/` pruned | #48 | 2026-10-30 | Six commands and five agents became two skills (`/arch-review`, `/security-review`) and one agent (`test`). The scaffolding commands were never used and had drifted (`/new-migration` still created revisions the project no longer adds), and the reviewer checklists copied rules that had since changed (repositories passed to use cases, before the unit of work) |
| Rules into tooling | #49 | 2026-10-30 | import-linter checks the hexagonal layering in `make lint`, pre-commit and CI, so the core architecture rule no longer depends on a review. A Claude Code hook runs Ruff on each edited file and feeds the errors back to the agent |
| Layer rules nested | #383 | 2026-12-05 | The rules of one layer (models and repositories, wiring, API, CLI) left the root `AGENTS.md` for an `AGENTS.md` next to their code, loaded when the agent works there: the always-loaded file went from 26 KB to 20 KB. The `test` agent, almost never run, was dropped; its Dead End template moved to `tests/AGENTS.md` |
| A review no one skips | #383 | 2026-12-05 | `/arch-review` and `/security-review` were run when remembered: convention slips reached the PRs (#384). `/pre-pr` now runs the gates, then five reviewer subagents picked by the paths of the diff, in parallel, before it opens the PR; a hook refuses `gh pr create` from a HEAD it did not validate |
| Procedures into skills | #383 | 2026-12-05 | The procedures repeated at each ticket, the schema change and the cleanup after a merge, were written in the conversation each time and a step could be forgotten. They became skills with scripts: `/schema-change` never touches the user's database, `/post-merge` closes the issues GitHub doesn't close from an integration branch |
| Short reviewer reports | #414 | 2026-12-05 | A session ran out of context during `/pre-pr`: the reviewers' reports, a few thousand tokens each, quoted the code and the rules and listed what complied. They now give their findings only, one line each, and one line for what they checked; every PR lists the tokens and the time of each reviewer, to weigh their cost against what they find after a few PRs |
| Judgements into rules | #420 | 2026-12-05 | The cost review after six PRs found two checks resting on judgement. Comment lines over 119 characters reached a reviewer, as Ruff format wraps no comment: Ruff's `W505` now fails `make lint` on them. Security and perf were skipped by hand on comment-only diffs: `route.sh` now leaves them out when the code of a source is the same at the base, comments, docstrings and layout aside |
| Conventional commits | from `d80bc85` | 2026-05-23 | `feat:` / `fix:` / `chore:` prefixes from late May |

## Growth

Measured with `git ls-tree` / `git show` on each revision (Python lines under `museflow/`, `def test_` occurrences under `tests/`):

| Revision | Date | Source lines | Test functions |
|---|---|---|---|
| Baseline `16c9ce7` | 2026-02-25 | 3,430 | 238 |
| Claude Code start `2349370` | 2026-03-20 | 5,909 | 358 |
| `v1.0.0` (`9dcf396`) | 2026-05-23 | 9,063 | 587 |
| `aebe41d` | 2026-10-25 | 12,122 | 1,000 |
| `HEAD` (`2882b4c`) | 2026-12-06 | 26,477 | 1,936 |

The project grew roughly 4.5 times in source and 5.4 times in tests after the agent was introduced, while the 100% branch gate stayed on. That is the claim the structure is designed to support; it is not evidence that the code is flawless.

## How it works day to day

```mermaid
flowchart LR
    H["Human: intent and review"] --> P["Plan for large features"]
    P --> C["Claude Code session"]
    CL["AGENTS.md<br/>always loaded contract"] --> C
    CV["nested AGENTS.md<br/>loaded where the work is:<br/>tests, a layer, docs"] --> C
    C --> D["Diff"]
    D --> A["/pre-pr: gates, then reviewer<br/>subagents in parallel"]
    A --> H
    H -->|"approve or reject"| G["Commit"]
```

- **[`AGENTS.md`](https://github.com/ychab/museflow/blob/main/AGENTS.md) is the always-loaded contract**: stack, architecture, transactions, naming, style, logging and error handling. It is short on purpose (see the diets above): rules that tooling enforces are left to the tooling, and examples are pointers to canonical files rather than code blocks that drift. Claude Code reads it natively, so there is no `CLAUDE.md`, and any other agent tool reads the same file.
- **Nested `AGENTS.md` files hold the rules of one place**, loaded only when the agent works there: [`tests/AGENTS.md`](https://github.com/ychab/museflow/blob/main/tests/AGENTS.md) for the tests, `migrations/` and `docs/` for theirs, and one per layer for the models and repositories, the wiring, the API and the CLI (#383). They were long kept to one, as rules scattered across many directories are hard to keep track of; the root file lists them all, and the rules of a layer are read by whoever works in it rather than by every session.
- **A review runs before every PR, not when remembered.** `/pre-pr` runs the gates, then the reviewer subagents the diff calls for, in parallel. Each starts without the conversation, so it sees what the code says, not what the author meant; each reads only the rules of what it reviews, the `AGENTS.md` of the layer rather than a copy, and holds only what a review adds: a checklist of recurring slips, known exceptions, severities, a verdict, and a report of the findings only, as the session that runs it reads every line. A hook refuses `gh pr create` from a HEAD `/pre-pr` did not validate: a rule the agent could skip became one it can't.
- **Agents are specialised teammates**, "virtual teammates with roles" in the author's words, explicitly not people. They are now the five reviewers `/pre-pr` runs; `test`, almost never run, was dropped in #383: the session fixes its own tests under the Dead End Protocol, now in `tests/AGENTS.md`.
- **Tools check what they can.** import-linter, Ruff and mypy run in `make lint`, pre-commit and CI, whatever wrote the code; a Claude Code hook runs Ruff right after each edit so the agent fixes its mistakes as it goes. Reviews are left with what tools can't see.
- **The human decides and reviews every diff.** Nothing is merged on an agent's say-so, and the 100% branch gate, Ruff, mypy and deptry run regardless of who wrote the change.
- **Plan first for large features**, so the review happens on a short plan before it has to happen on a large diff.

### Rules added over time

The contract is edited as patterns that keep coming back wrong are identified. Examples, found with `git log -S"<rule text>" -- CLAUDE.md` (the file was `CLAUDE.md` until 2026-10-30):

| Rule | Commit | Date |
|---|---|---|
| Never create `_make_*` test-data helpers; use factories | `892526e` (reworded in `a36adc3`, `55bbeb3`) | 2026-04-11 |
| Group function parameters by role; DI parameters contiguous | `f5f59d5` | 2026-05-29 |
| CLI output belongs in the callback, not in `*_logic` | `bebd543` | 2026-06-13 |
| No `assert` in production code | `78d874a` | 2026-06-27 |
| Group same-kind module members; everything written for the repo is English | `7d1746b` | 2026-10-24 |
| No duplicated inner functions (centralise as a decorator) | `a8ad2dc` | 2026-10-25 |

Most rules are advisory to the agent and enforced by review, not by tooling, so they can drift: the `assert` ban dates from June, yet two `assert` statements had crept into production modules. It is now enforced by Ruff (`S101`) and none remain. Moving a rule from prose into a lint rule is the more durable fix when one is available.

## Skills, agents and hooks

The project configures [Claude Code](https://claude.ai/claude-code) through `AGENTS.md`, `.claude/skills/`,
`.claude/agents/` and `.claude/hooks/`.

```mermaid
flowchart TB
    W["The session writes the code<br/>AGENTS.md + the nested one of each layer"] --> P["/pre-pr, in the session"]
    P --> G["gates.sh: lint, OpenAPI,<br/>docs, tests"]
    G --> R["route.sh: the paths of the diff<br/>pick the reviewers"]
    R --> RV["reviewer subagents, in parallel,<br/>read-only, without the conversation"]
    RV --> F["one report: the session fixes,<br/>runs the gates again"]
    F --> PR["the PR, opened by /pre-pr"]
    H["hook on gh pr create:<br/>HEAD validated by /pre-pr?"] -.->|"no: blocked"| PR
```

| Piece | What it does |
|---|---|
| `/pre-pr` (skill) | Runs inline, keeping the ticket's context: the gates, the reviewers, one consolidated report, the fixes, then the PR |
| `gates.sh`, `route.sh` | Scripts of the skill: the same gates and the same routing every time, whatever the shell. The gates list the deprecation warnings of the tests without failing on them: the session fixes each one or opens an issue |
| `code-reviewer` | The source against the root `AGENTS.md` and the nested one of its layer, with the slips that came back |
| `test-reviewer` | The tests against `tests/AGENTS.md`: what they prove, not whether they pass |
| `docs-reviewer` | The pages and instruction files against `docs/AGENTS.md`, the privacy rule, and the code they describe |
| `security-reviewer` | Auth, endpoints, adapters, settings and dependencies (`uv audit`), when the diff touches them |
| `perf-reviewer` | Every I/O, the async flow and the order of the steps, sized for a handful of users; `EXPLAIN` on new queries |
| `/schema-change` (skill) | Regenerates `initial.py` on a scratch database and checks the upgrade SQL against a fresh schema; the user's database is never touched |
| `/post-merge` (skill) | Back on the base, pulled, the branch deleted, the issues closed by its script: GitHub reads `Closes #N` only on the default branch |
| `ruff.sh` (hook) | Formats and lints each Python file right after the agent edits it |
| `pre-pr-gate.sh` (hook) | Refuses `gh pr create` from a HEAD `/pre-pr` did not validate; a hotfix of a few lines passes |

A skill runs in the session and sees the conversation; a subagent starts cold, with its own prompt and tools, and
returns only its report; a hook is a script the harness runs, which the agent can't forget and which costs no context.
The reviewers are subagents for their fresh eyes and their tools: none can edit a file, so a review never fixes in
place what the author should see.

## Lessons

**What worked**

- **Conventions first.** Writing `CONVENTIONS.md` before any agent existed gave the agent something concrete to imitate and gave reviews something concrete to check against.
- **Reviewers on a separate pass.** `arch` and `security` (later the `/arch-review` and `/security-review` skills, now reviewer subagents run by `/pre-pr`) drove fix commits within days of being introduced (listed above), because a reviewer with a narrow checklist catches what a generating session overlooks.
- **A cap on flailing.** The Dead End Protocol turns "the agent is stuck in a loop" into "the agent stops and offers three options", which keeps the human in the decision.
- **Plans before code**, for the features large enough to need one.
- **The 100% branch gate as a backstop.** It makes unreviewed shortcuts visible regardless of who wrote them.

**What did not**

- **Local-model tooling.** A Continue plugin with a local Ollama `qwen2.5-coder` model was added in `fca41e1` and removed 24 minutes later in `6057540` (2026-03-29); aider left only a `.gitignore` entry (`19682fe`). Neither fit the workflow.
- **repomix.** Useful while pasting code into a chat window, redundant once an agent could read the repository itself; removed in `107aa9d`, almost four months after it was added.
- **Oversized always-loaded instructions.** `CLAUDE.md` grew to 442 lines and was loaded into every session. Cutting it to 245 kept the rules that change behaviour and moved detail to `CONVENTIONS.md` and per-directory files. A second pass halved it again: `CONVENTIONS.md` mostly repeated it, so both became one `AGENTS.md`, and the testing rules moved to `tests/AGENTS.md`. A third pass (#383) moved the rules of each layer next to its code.
- **Tooling nobody ran.** Four scaffolding commands (`/new-feature`, `/new-provider`, `/new-migration`, `/add-tests`) and two agents (`python`, `engineer`) were never part of the routine. Unused, they drifted from the code without anyone noticing; they were removed in #48. Lint fixing is left to `make lint` and exploring to Claude Code's built-in agent. The `test` agent went the same way in #383, and the review skills, run when remembered, became subagents that `/pre-pr` runs every time.
- **Rules without enforcement.** Prose rules drift (see the `assert` example above, now enforced by Ruff `S101`). The layering rule took the same path: written in the instructions and checked by a review agent, it is now a set of import-linter contracts.
