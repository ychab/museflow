# MuseFlow agent guidelines

The instruction file for coding agents, at the root of a tree of them. Claude Code reads them natively: never add a
`CLAUDE.md` or `CLAUDE.local.md`, which would replace them. A nested `AGENTS.md` is loaded when working in its folder:
testing rules in `tests/AGENTS.md`, schema change rules in `migrations/AGENTS.md`, documentation rules in
`docs/AGENTS.md`, and the rules of a layer next to its code (see [Infrastructure](#infrastructure)). Creating a file
or editing one through the shell loads none: read the folder's `AGENTS.md` yourself first. The Claude Code skill
`/pre-pr` and the reviewer subagents it runs live in `.claude/`.

## Stack & tools
- **Python:** 3.15 managed by `uv`
- **Frameworks:** FastAPI (API), Typer (CLI), SQLAlchemy 2.0 async, Pydantic v2
- **HTTP:** httpx (async), tenacity (retry logic)
- **Quality:** Ruff, mypy (strict), deptry; pytest + polyfactory + WireMock, 100% branch coverage
- **DB:** PostgreSQL only (PostgreSQL-specific features throughout)

## Commands
- `make install` — install deps + pre-commit hooks
- `make lint` — format + type check + dependency check + import contracts (`lint-imports`)
- `make test` — all tests with 100% branch coverage (`make test-unit` / `make test-integration` for targeted runs)
- `make up` / `make down` — Docker (DB + WireMock)
- `make run` — FastAPI dev server; `make docs-build` — strict docs build
- `make e2e-up` then `make e2e-journey` — the offline stack of the web client's e2e tests (`e2e/`), and a user's first
  journey against it: run it after a change of a provider or LLM adapter, whose stubs live in `e2e/wiremock/` too
- `make openapi` — regenerate `openapi.json`, the web client's contract, after any change of a route or an API schema;
  the `openapi` pre-commit hook runs it, and a test fails while the file is stale

Before considering a task done, run `make lint` and the relevant tests. Before a PR, run `/pre-pr`: the gates, the
reviews, then the PR itself; a hook refuses `gh pr create` from a HEAD it did not validate.

Never edit a file while the gates or the tests run: shifted lines break the coverage report.

## Language
Everything written for the repo is in English, whatever the conversation language: code, comments, docstrings, logs,
CLI help, tests, commit messages, issues, PR descriptions, plans and docs.

## Less is more
The simplest solution that meets the need, in few lines, in code as in docs: it is the easiest to read and to
maintain, for a human as for an agent.

## Architecture: Clean / Hexagonal

```
museflow/
├── domain/          # Pure Python — NO framework imports ever
│   ├── entities/    # frozen dataclasses
│   ├── value_objects/ # business values: words of the domain language (a listening period, a blacklist)
│   ├── mappers/     # pure functions between two domain shapes (entity ↔ value object)
│   ├── utils/       # pure functions (text normalization, fingerprinting, locale validation)
│   ├── exceptions.py
│   ├── enums.py     # all StrEnum / IntFlag definitions
│   ├── const.py     # all domain constants
│   └── types.py     # type aliases only
├── application/     # Orchestration — depends ONLY on domain
│   ├── use_cases/
│   ├── services/    # application services, shared by use cases (e.g., LLMUsageService)
│   ├── utils/       # pure helpers shared by use cases
│   ├── inputs/      # command/input schemas
│   ├── outputs/     # shapes handed to the entrypoints for display, by theme (stats, LLM usage, progress events)
│   ├── mappers/     # pure functions between a domain shape and an input schema
│   ├── ports/       # ABC interfaces (unit of work, repositories, providers, advisors, security, file storage,
│   │                # archive)
│   └── types.py     # the markers ending the type of a free text (`Cleaned`, `Storable`)
└── infrastructure/  # Implements ports
    ├── adapters/    # database (models, repositories, unit of work), providers, advisors, enrichers, profilers, progress,
    │                # storage, archive, queue, rate limiter
    ├── entrypoints/ # api (FastAPI), cli (Typer), worker (Celery, and the relay publishing the jobs), wiring.py (the
    │                # adapters, built for all of them)
    ├── observability/ # loggers/: the setup of the logs; telemetry/: OpenTelemetry's setup, our metrics, the trace
    │                  # context carried between processes
    ├── resources/   # the clients of the process, one module per server: postgresql (engine, session factory), redis, s3
    ├── settings/
    └── utils/       # pure helpers shared by adapters and entrypoints (formatting)
```

The layering is enforced by import-linter: the contracts live in `pyproject.toml` (`[tool.importlinter]`).

## Domain
- Entities are `@dataclass(frozen=True, kw_only=True)` with no framework imports. Canonical: `domain/entities/track.py`.
- Business rules only, in `__post_init__`. Never enforce DB limits (varchar lengths) here.
- Permanent computed fields (fingerprint, normalized genres): set in `__post_init__` with `object.__setattr__`.
  Dynamic fields: `@property`.
- External IDs and slugs are passed in by the mapper, never generated in the entity.
- A bound on a word of the domain (a track name, a fingerprint) is a domain constant whatever its number comes from,
  the test being that the rule would hold with another storage: the application inputs check it, the column reuses it,
  the entity checks nothing; a bound of one technology alone (a cursor, a provider's format) stays in its adapter or
  entrypoint.
- An entity often written on one line gives that text in its `__str__` (`Track`, `Playlist`), not every entity: the
  messages and the logs use it, never their own. It is plain text: the CLI escapes it where Rich reads markup. Tables
  keep their columns, and the LLM prompts their own format, except the advisor's list of tracks kept: a change of
  `Track.__str__` changes that prompt. It never holds personal data or a secret: that of `User` is its id.
- A token, a secret, a password, a hash or an email stays out of the `repr` of the domain objects and of the
  application's inputs and outputs, with `field(repr=False)` (`Field(repr=False)` in Pydantic): a log or an f-string
  falls back to it. Canonical: `domain/entities/user.py`.

## Application
- **Ports** are `abc.ABC` + `@abstractmethod`. They accept input schemas and return domain entities or outputs.
- **Outputs** (`outputs/`) are the frozen dataclasses the use cases and ports hand over for display, with no business
  rule: statistics, an LLM usage summary, progress events. The test is what a shape is, not which layer uses it: a
  word of the domain language (a listening period, a discovery strategy) is a value object of the domain, even when
  only the application handles it. A `*Result` / `*Report` stays in its use case module; `outputs/` holds what
  several use cases or a port share, in the module of its theme (`outputs/stats.py`).
- **Inputs** are named as in [Naming](#naming). Pydantic `BaseModel` when the application gets raw data to validate:
  the entries of an imported file (`RatingEntryInput`), an entity write with validators (`UserCreateInput`), a job
  input read back from its JSON (`ImportStreamingHistoryJobInput`). `@dataclass(frozen=True, kw_only=True)` when code
  builds it from values already typed: a flow config (`EnrichTracksConfigInput`), an entry an adapter maps from its
  validated DTO (`StreamingHistoryEntryInput`). Pydantic is the one outside library the application uses: a
  validation library with no I/O, kept out of the domain.
- **Free texts**: PostgreSQL stores neither a NUL nor a lone surrogate, and fails the save. The type of a free text
  that reaches it, one no pattern already constrains, has a maximum and ends with `Cleaned` or `Storable`
  (`application/types.py`): `Cleaned` for a text to be read (a title, a prompt), `Storable`, which refuses, for one
  that finds something (a name, a filter). The API and the CLI share the type (`PlaylistPrompt`). A whole document is
  covered where it is decoded: `read_yaml` refuses it, `to_storable` cleans a JSON answer (Spotify, the LLM). The
  streaming history, read as a stream, is cleaned per name (`SpotifyHistoryName`).
- **Use cases** are standalone async functions by default (`use_cases/user_create.py`). Use a class with a named method
  when it holds injected dependencies and is called with user-specific args (`use_cases/track_history_import.py`), and a
  class with one method per step when the entrypoint calls several steps of one flow, e.g. find, confirm, then delete
  (`use_cases/track_delete.py`): what scopes the whole flow (user, provider) goes in `__init__`, so every step
  shares it.
- **Every entrypoint action goes through a use case**, even a thin one that only reads a repository
  (`use_cases/taste_profile_list.py`): the use cases list what the application does, and an API reuses them as is.
  The entrypoint keeps only its own concerns (parsing, finding the user, output).
- **Application services** (`services/`) hold orchestration shared by several use cases, ports included
  (`services/discovery.py`). A service is a class: the ports it uses go in `__init__`, the per-call inputs in its
  methods. A use case builds it in its own `__init__` from the ports injected there; it is never injected itself, as it
  is application code, not a boundary: tests mock its ports, not the service. Only use cases call them, never an
  entrypoint; a use case never calls another use case. Pure helpers without ports go in `utils/`, and a step of a
  service that needs no port moves there too (`utils/discovery.keep_new_tracks`).
- Ports come in as parameters (DI). Never instantiate a repository in a use case: reach it through the unit of work
  (`uow.tracks`, `uow.playlists`, …).
- **The use case owns the transactions.** Each `async with uow:` block is one short transaction: a clean exit commits,
  an exception rolls back, `await uow.rollback()` discards on purpose. Open a block per step:
  - reads that feed a remote call (LLM, provider) sit in a block closed **before** the call: never a remote call, a
    user prompt or a long wait inside a block (`DATABASE_IDLE_IN_TRANSACTION_TIMEOUT` kills such a session);
  - a step that must survive a later failure (paid LLM batch, checkpoint, import chunk) gets its own block;
  - writes that must succeed or fail together (a partial state would be *wrong*, not merely incomplete) share one block.
  When a flow mixes a remote side effect with local writes, do the remote call first. Blocks don't nest; one `uow`
  instance serves one flow at a time.

## Infrastructure
- **Shared code:** `adapters/common/` holds adapter code shared by several adapters of one kind (the OpenRouter client,
  validation and self-healing of the LLM adapters in `common/llm/`). A pure helper that adapts nothing (formatting a
  duration) goes in `infrastructure/utils/`, grouped by subject in a few modules, never one module per function: the
  entrypoints import it there without reaching into an adapter.
- **External APIs** (Spotify, OpenRouter): DTOs are Pydantic models matching the external shape exactly; standalone mapper
  functions (`to_domain_track(dto) -> Track`) hold the transformations (`providers/spotify/mappers.py`).
- **Layer rules** live next to their code, each loaded when the agent reads a file of its folder:
  `adapters/database/AGENTS.md` (models, repositories), `entrypoints/AGENTS.md` (wiring, entrypoint parameters),
  `entrypoints/api/AGENTS.md` (API schemas and errors), `entrypoints/cli/AGENTS.md` (CLI).

## Naming
| Name | Meaning | Type |
|------|---------|------|
| `user` | Domain entity | frozen dataclass |
| `user_db` | SQLAlchemy model | MappedAsDataclass |
| `user_in` | Input schema | Pydantic / dataclass |
| `user_dto` | External API DTO | Pydantic |

Functions and use case classes start with a verb, classes holding data are nouns; the object is the noun of the data
(`enrichment`, `ratings`), the verb names the action only (`enrich`, `rate`). Use cases speak CRUD (`create`, `get`,
`update`, `delete`) whenever it fits, a domain verb otherwise (`import`, `enrich`, `rate`): they display
nothing and other use cases reuse them. Entrypoints use the concrete user-facing verb (`taste view` calls
`get_taste_profile`). Modules put the theme first so that `ls` groups a feature, which also keeps the module name
apart from its function (`user_create.create_user`). The theme is one of a closed list of features, singular:
`user`, `provider`, `track`, `playback`, `taste`, `playlist`, `blacklist`, `stats`, `llm_usage`, `llm_budget`, `job`;
a new feature adds its theme here. A use case covers one object (`track_history_import`, not `history_import`):
another object gets its own use case, so its own module.

| What | Pattern | Example |
|------|---------|---------|
| Use case module | `<theme>[_<object>]_<verb>.py`: the object when it is not the theme, the verb of the function; `list` for a collection read | `track_ratings_import.py`, `playlist_get.py`, `playlist_list.py` |
| Use case function / class | `<verb>_<object>` / `<Verb><Object>UseCase` | `import_ratings`, `EnrichTracksUseCase` |
| Read use case | `get_`, the plural says a collection; `count_` a number | `get_taste_profile`, `get_taste_profiles` |
| Use case outcome | `<Verb><Object>Report` for a batch run, `<Verb><Object>Result` otherwise; a read names the object alone, its verb only says how the data is fetched | `ImportRatingsResult`, `TopTagsResult` |
| Entity write input | `<Entity><Action>Input` | `UserCreateInput` |
| Flow config input | `<Verb><Object>ConfigInput` | `EnrichTracksConfigInput` |
| Job input, kept as the job's JSON | `<Verb><Object>JobInput` | `ImportStreamingHistoryJobInput` |
| Imported file entry | `<Noun>EntryInput` | `RatingEntryInput` |
| Repository method | The repository names the object: `get` / `get_by_<field>` one, `get_list` a filterable collection, `get_<other>s` another object; `create`, `update`, `delete`, `bulk_<verb>` for a batch, `purge` all of a user's rows; a domain verb when it fits better | `tracks.get_list`, `get_user_track_ids`, `bulk_upsert`, `consume` |

Never name a method after a builtin type (`list`, `dict`, `set`, `type`): in its class body it hides the builtin, and
every annotation of the class that uses it (`list[Track]`) then names the method.

Three words of the login stay apart, so that a search finds one thing:
- `auth` is the OAuth of the providers only (`ProviderAuthToken`, `oauth-flows.md`);
- `security` is the mechanics of our tokens and secrets: hashing, signing, their formats (`ports/security.py`,
  `outputs/security.py`, `utils/security.py`, `adapters/security.py`);
- `user_session` is the business object, one login on a device (`UserSession`, `uow.user_sessions`,
  `user_session_refresh.py`). A bare `session` is always the SQLAlchemy one.

A method named `record_*` records a measure in an OpenTelemetry instrument, the verb of its API
(`JobMetrics.record_ended`): never a write to the database, which has the verbs of the repositories. Our instruments
live in `observability/telemetry/metrics/`, one module and one class per theme, all class methods: an instrument is
global to the process, as a logger is, so the class is never built nor injected.

## Types & style
- Strict type hints everywhere, tests included. `str | None`; IDs are `uuid.UUID`, except the technical
  records of the OAuth flow (state, provider token), which keep an `int`. No `Any` unless justified.
- A signature fits on one line, or has one parameter per line with a trailing comma; never all parameters together on
  one indented line.
- Parameters grouped by role: inputs first, then the unit of work, then other ports. DI parameters stay contiguous;
  a new port goes next to the others, never at the end.
- No single-letter names, except in comprehensions, lambdas, loop indexes and `except ... as e`.
- No private function called only once: inline it.
- Public members first, private helpers (`_`-prefixed) after: a reader opens a module for what it exposes. A helper
  run at import time (a decorator argument such as `_is_retryable_error`) stays above its first use. Group members by
  kind; never class/function/class.
- Module-level names (constants, type aliases, instances) sit at the top, right after the imports, never between two
  classes or functions: a reader finds them in one place, before the code that uses them. Only one built from a class
  or a function of the module follows it (`app_settings`, a `Depends` alias), as does an LLM response schema, next to
  the model it mirrors.
- A method taking a collection never checks that it is empty: the caller does, where the rule reads
  (`if usages:` before saving them), and the tests guard it, as an empty bulk `INSERT` fails at once.
- No `return` inside a `try` block that has a `finally:`: assign the result in the `try`, then return it after the
  statement, so the exit point stays visible.
- No duplicated inner functions: a closure repeated in several places becomes a decorator or shared helper
  (e.g. `@self_heal`).
- A helper that only builds instances of one class is a classmethod of it, an alternative constructor named after
  what it builds from (`SpotifySearchArtistQuery.by_release_years`), not a module function next to it; what only
  shapes the build (the current year) is a parameter, not a field. A mapper between two shapes (DTO or input to
  entity) stays a standalone function, as does a builder from an input the class's layer must not know.
- A standalone mapper is named `to_<target>`: its module names the source (`spotify/mappers.py`:
  `to_domain_track`). When two sources of one module give the same target, it adds `_from_<source>`
  (`to_domain_track_from_episode`). A bare `from_<source>` is a classmethod, whose class names the target
  (`PlaylistModel.from_entity`).
- Every constant is `Final[T]`: in a class body too, where `Final` alone already makes it a class variable. A constant
  only one class uses lives in that class (`_`-prefixed when private); module level is for one several members of the
  module share, one imported elsewhere, or one only a Pydantic model uses (in a model body, `Final` turns into a field
  or a private attribute). One imported elsewhere goes in the module of its theme (`api/errors.py` for the error
  answers) or the `const.py` of its layer or entrypoint, never in a `utils` module, which holds functions. An
  instance that stands for a type, a Pydantic `TypeAdapter`, is named in CapWords as the type it adapts
  (`JobResponseAdapter`): it is used as that type, through its methods, never read as a value.
- **Blank lines** split a body into its steps, never inside one. A statement that exists only for its neighbour
  belongs to its step:
  - a block (`for`, `while`, `with`, `try`, an `if` chain, `match`) or a statement spanning several lines is a step,
    with one blank line before and after; a variable only that block uses sticks to it, one several steps use is a
    step of its own (`now`, read by two checks);
  - a guard (`if` without `else` ending with `raise`, `return`, `continue`, `break`) sticks to the statement it checks
    or to the one it makes possible; checks of one kind in a row (validation, confirmation) form one step;
  - a default that the next `if` overrides sticks to it; a result that the body accumulates (a list, a counter) is a
    step of its own when the body starts with it, set apart from the `return`; set further down, it sticks to the
    loop that fills it, as does what finishes it (a sort);
  - a database access always breathes, so that no remote call slips into a transaction: an `async with uow:` block, or
    a repository call among other statements, has one blank line before and after, which wins over the rules above;
    several calls in a row form one step;
  - the closing log, or an `if ...: return` right above, sticks to the final `return`;
  - a body of one or two statements stays compact; a table printed by a command (its columns, the loop adding its
    rows, the print) is one step; in tests, arrange / act / assert.
- A comment says why, the idea a reader can't see in the code: never how the code works, the current value of a
  setting, or what another file or component does, which change without the comment and then mislead. A constraint a
  library or a protocol puts on us is a why: it stays (`adapters/archive/zip.py`, the errors `zipfile` raises).
  - Keep: an accepted risk, a measure behind a choice, the unit or the special values of a setting (`0 disables
    it`), a field whose name alone is ambiguous (`tag  # a genre, a mood or a locale`), a label over a group of
    members (`# --- User exceptions ---`).
  - Drop: what a name or a type already says, the number of a closed issue: no reader opens one to understand a
    line, so its reason goes in words (an open issue that will change the code keeps its number). The `refs` gate of
    `/pre-pr` flags every number in the comments and docstrings of `museflow/` and `tests/` that is not an open issue.
- No docstrings for obvious code; only for ports, complex algorithms and non-obvious `Raises:`. Google style, without
  repeating the types. A docstring gives the idea, not the steps the code shows; `Args:` and `Returns:` list only
  what the name and the type don't say (a constraint, a unit, what None means), never an injected port. No class
  docstring that names its kind (`Port for…`, `Use case for…`) or repeats its method's.

## Logging and errors
- `logger = logging.getLogger(__name__)`. Levels: ERROR unrecoverable, WARNING handled but unexpected, INFO milestones
  only, DEBUG flow.
- f-strings are fine for messages. Add `extra={}` when the data is worth querying in an aggregator (IDs, counts):
  only the `json` handler ships it. The message stands alone all the same: the terminal handlers (`console`, `rich`)
  never print `extra`, so a warning needs its context (status code, step, track) in the text. Streams, handlers and
  `--verbose` vs DEBUG: `docs/technical/logging.md`.
  In `except` blocks, the traceback carries an unexpected error: `logger.exception(...)`, or
  `logger.warning(..., exc_info=True)` when the run goes on; the message gives the context. An expected error that
  its message explains (a rate limit, a rejected query) logs no traceback.
- Never log secrets (tokens, passwords): log IDs.
- Catch the exceptions you expect, by name. `except Exception` only where every failure gets the same answer, never
  to silence one:
  - a boundary that cleans up, fails the job or shows the error, then raises again or exits (`worker/jobs.py`);
  - a library fed untrusted input whose errors are no documented contract, turned into one exception of ours
    (`zipfile` on an upload, `adapters/archive/zip.py`): the `try` holds only that call, our own exceptions
    raised inside are raised again first, and a comment says why.
- Domain exceptions live in `domain/exceptions.py`; adapter-specific ones in their adapter package.
- An exception ends in `Error`, as in the standard library (`ValueError`): `UserNotFoundError`, even when the caller
  handles it as an expected outcome (`TasteProfileBuildPausedError`). Only a control-flow signal that never reaches a
  user drops the suffix, like `StopIteration` (`RateLimitRetry`, caught by the retry loop).
- In tenacity adapters, `_is_retryable_error()` explicitly returns `False` for every non-retryable exception.
- No `assert` in production code (Ruff S101): raise `ValueError` at the top of the function for contract violations;
  where mypy can't narrow after the guard, use `# type: ignore[union-attr]` at the call site.

## Issues and PRs
- The backlog lives in GitHub issues; a PR closes its issue with `Closes #N` (the rest of the body: see `/pre-pr`).
- An issue is short: a context paragraph, **Plan**, then **Done when** (or **Next time it fails** for a bug not yet
  reproduced, e.g. #85). A **Model** line before the plan suggests who writes it, with the reason in a few words:
  Sonnet for a settled plan on a known pattern, whose mistakes the gates catch; Opus for an open design, concurrency,
  security, a schema change or an external API. Labels come from the repo's list. The title is a few plain words
  naming the subject ("Album covers"), not a sentence describing the solution: a milestone's list then reads at a
  glance, and the plan goes in the body.
- Every open issue has a milestone once triaged: a release (e.g. `V4`) when it is planned, `Backlog` when it is
  accepted but not planned. The user triages: an agent creates an issue without a milestone unless the user names
  one, so that `no:milestone` lists exactly what is left to triage.
- Issues, PRs and docs are public: never real user data (genres, artists, taste profiles, listening history), only
  counts, costs and fictional examples.
- Run `gh` from the repo's folder. `gh issue view` fails without `--json title,body,comments`, and `gh pr edit` fails
  outright: use `gh api -X PATCH repos/ychab/museflow/pulls/<N>`. A body written to a file goes out from a script
  under `set -euo pipefail` that checks the file is not empty: an empty one erases the issue or the PR.

## Testing
100% branch coverage; integration tests first, unit tests for error paths. Full rules: `tests/AGENTS.md`.

**Dead End Protocol:** after 3 failed attempts to fix the same problem, stop and report options A/B/C instead of
looping (template in `tests/AGENTS.md`).
