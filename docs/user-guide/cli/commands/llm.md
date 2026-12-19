# `llm` commands

Look back at what the LLM calls cost. Every paid command (`taste build`, `playlist discover`, `playlist explore`, `enrich tracks`) saves
its tokens and cost as it runs, batch by batch or attempt by attempt, whatever the outcome: a paused build or a failed
discovery was billed too. See [Cost tracking](../../../technical/llm-pipeline.md#cost-tracking) for what is counted.

## `llm usage`

Sums the saved LLM usage, one row per group, then the total. It reads the local database only and costs nothing.
Without `--email`, it sums all the users and the service, which pays the enrichment: the overview of an instance. `MUSEFLOW_CLI_DEFAULT_EMAIL` does not apply here.

```bash
museflow llm usage [--email <email>] [--operation taste_build|discover|explore|enrich] [--since YYYY-MM-DD] [--until YYYY-MM-DD]
                   [--by operation|model|effort|step|month|profile|user|run ...]
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | all the users and the service | User email address. |
| `--operation` | all | Only the runs of this command: `taste_build`, `discover`, `explore` or `enrich`. |
| `--since` | none | Only the runs from this date on, in UTC. |
| `--until` | none | Only the runs up to this date included, in UTC. |
| `--by` | `operation` | How to group the rows (see below). Repeat it to combine groupings: one row per combination, one column per grouping. Each grouping may be given once. |

| `--by` | One row per | Order |
| --- | --- | --- |
| `operation` | command: `taste_build`, `discover`, `explore`, `enrich` | most expensive first |
| `model` | model OpenRouter actually served, fallbacks included | most expensive first |
| `effort` | reasoning effort asked for the step: `minimal`, `low`, `medium`, `high`… | most expensive first |
| `step` | pipeline step: `advisor`, `enricher`, `profiler segment`, `profiler merge`, `profiler reflect` | most expensive first |
| `month` | calendar month, in UTC | chronological |
| `profile` | taste profile the run built or used; `(none)` for an enrichment or a deleted profile. Without `--email`, prefixed with the user's email (`user@example.com / evening`), since profile names are unique per user only | most expensive first |
| `user` | user's email, `(service)` for what the service paid; only without `--email` | most expensive first |
| `run` | command run, shown by its start (UTC), e.g. `2026-11-03 10:20:51`; add `--by operation` or `--by profile` to see what it was | chronological |

With several groupings, the rows are sorted level by level, in the `--by` order: `--by model --by effort` puts the
most expensive model first, then its efforts, most expensive first, whatever the other models' efforts cost.

**Examples**

```bash
museflow llm usage --email user@example.com --by month --since 2026-01-01
museflow llm usage --by model --by effort --operation enrich
museflow llm usage --by month --by model --since 2026-09-01 --until 2026-11-30
museflow llm usage --by user
museflow llm usage --email user@example.com --by run --by operation --since 2026-11-01
```

**Output.** A `LLM usage` table with one column per grouping, the runs (command executions), the calls, the prompt,
completion and reasoning tokens, the cost in dollars and the time spent waiting for the model, then a `Total` row: the
grand total, without subtotals. A run that spans several groups (a build calls several steps) counts once in the total.
With `--by run`, each row is one run: the runs column is left out and the total reads `Total (<n> runs)`.
`No LLM usage recorded.` when nothing matches.

!!! note
    The history lives in the database: a database reset wipes it. Export it first with [`llm export`](#llm-export).

## `llm export`

Exports the LLM usage history of the user, or of the service, to a YAML file, one entry per row: run, operation, step, model, reasoning effort,
tokens, cost, time and date. The profile travels by name, the playlist by its provider ID.

```bash
museflow llm export [--email <email> | --service] --output <path>
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--service` | off | The usage of the service, in place of a user's; not with `--email`. |
| `--output` | required | Path to the output YAML file. |

**Output.** `Exported <n> LLM usage row(s) to <path>`.

## `llm import`

Imports a file produced by `llm export`, in one transaction. A row already there (same run, step and model) is
skipped, so importing twice adds nothing. Each row keeps its date, so `--by month` and `--since` give the same
figures as before the export. Each link, to the profile or to the playlist, is restored when its target exists:
import them first ([`taste import`](taste.md#taste-import), [`playlist import`](playlist.md#playlist-import)).

```bash
museflow llm import [--email <email> | --service] --input <path>
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--service` | off | The usage of the service, in place of a user's; not with `--email`. |
| `--input` | required | Path to the input YAML file. |

**Output.** `Imported <n> LLM usage row(s) (<m> already there).`. A missing file or invalid YAML ends with an error, as
does `--service` with the file of a user: the service only pays the enrichment.

## `llm budget`

Caps what a user may spend on LLM calls through the API, per calendar period in UTC: the `day`, and the ISO `week`
from Monday 00:00. Over a budget, the API refuses the user's paid jobs (taste build, discovery and exploration
playlists) with a `429` until the period ends. A playlist already queued runs to its end; a taste build stops before
its next paid step, and resumes when queued again after the period. The CLI is never capped. A period without a budget
of its own takes the default of the settings, `MUSEFLOW_LLM_BUDGETS` (JSON, `{"week": 2}` by default: $2 a week, no
daily cap).

The service has budgets too, for the enrichment it pays itself: `MUSEFLOW_LLM_SERVICE_BUDGETS`, in the same format and
with the same default. They live in the settings only, and only the
[enrichment by the worker](enrich.md#scheduled-enrichment) stops at them: `enrich tracks` never does.

### `llm budget view`

Shows the budgets of the user, or of the service, what was spent over the current periods, and when each one resets. It reads the local
database only.

```bash
museflow llm budget view [--email <email> | --service]
```

**Output.** A table with the period, the budget (`(default)` for a user's that comes from the settings), the spend and the reset
time in UTC; a period over its budget is shown in red. `No LLM budget caps the spend of <email>.` (or `of the service.`)
when no period has a budget.

### `llm budget set`

Gives the user a budget of their own for a period, in place of the default. `0` forbids any paid job.

```bash
museflow llm budget set [--email <email>] --period day|week --amount <usd>
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--period` | required | The period the budget caps: `day` or `week`. |
| `--amount` | required | The most the user may spend over the period, in USD. |

**Output.** `LLM budget of <email> per <period>: $<amount>.`

### `llm budget reset`

Gives the user the default budget of a period again.

```bash
museflow llm budget reset [--email <email>] --period day|week
```

**Output.** `LLM budget of <email> per <period>: back to the default.`, or `already the default.` when the user had
no budget of their own.

!!! note
    The budgets live in the database and have no export: after a database reset, set them again.
