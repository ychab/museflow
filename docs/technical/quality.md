# Quality & testing

## Philosophy

The testing rules are written in [`tests/AGENTS.md`](https://github.com/ychab/museflow/blob/main/tests/AGENTS.md) and are meant to read as a contract: tests describe what the system promises, not how it is wired.

| Principle | In practice |
|---|---|
| **Plain over DRY (DAMP)** | A test reads top to bottom on its own: *descriptive and meaningful phrases* over *don't repeat yourself*. The arrange is shared through factories and fixtures named after what they give; the act and the asserts are written out in each test, even when repeated, so no helper hides what is checked. The source code is DRY, a rule living in one place; a test is factored last, as an indirection costs the reader more than the repetition costs the writer |
| **Integration tests are the primary focus** | Full flows run against a real PostgreSQL and WireMock stand-ins for Spotify, OpenRouter and Google, so SQL (including the `ON CONFLICT` merge rules), HTTP mapping and use-case orchestration are exercised together |
| **Unit tests fill gaps** | Error branches and edge cases that are awkward to reach end to end: rate-limit exhaustion, invalid LLM replies, empty inputs. Ports are replaced with `mock.AsyncMock` / `mock.Mock(spec=Port)` |
| **No fake in-memory repositories** | A fake repository is a second implementation that can disagree with the real one. The real one runs against a real database; the mock only asserts calls |
| **Do not mirror happy paths** | If an integration test covers the nominal flow, there is no unit test repeating it |
| **100% branch coverage, mandatory** | `fail_under = 100` with `branch = true`; coverage `source` includes `tests/` itself, so dead test code fails the gate too |
| **One test file per source file** | `museflow/application/use_cases/user_create.py` maps to `tests/unit/.../test_user_create.py` and `tests/integration/.../test_user_create.py`. Never consolidated, so the location of a test is predictable |
| **Typed test code** | Fixtures, factories and helpers carry full type hints, and mypy checks `tests/` as well |
| **Fixtures as close to use as possible** | Class, then module, then `conftest.py`; no `with mock.patch(...)` inside a test body, a fixture instead |
| **Factories, not helpers** | `polyfactory` factories (`DataclassFactory` for entities, `ModelFactory` for Pydantic, `SQLAlchemyFactory` for DB models, `TypedDictFactory` for TypedDicts). Module-level `_make_*` builders are banned |

Honest reading of the numbers: by count, unit tests outnumber integration tests (1,100 to 836 test functions). "Integration-first" describes where flows are proven and where effort goes, not the ratio of functions; the unit tests are many because every CLI command carries three small unit classes (parser, command, logic) beside one integration test of the logic.

## Numbers

Measured on the current tree:

| Metric | Value |
|---|---|
| Test functions (`def test_`) | 1,936 (parametrisation expands this at run time) |
| Test files | 316 (157 unit, 159 integration) |
| Unit / integration functions | 1,100 / 836 |
| Source lines (`museflow/`) | ~26,500 |
| Test lines (`tests/`) | ~41,900 |
| Coverage gate | 100% branch |

## Test infrastructure

**Real database, isolated per worker.** The integration suite creates a dedicated database at session start and drops it at the end. Under `pytest-xdist` each worker gets its own (`test_<name>_<worker_id>`), so parallel runs never share rows. The schema is created from the SQLAlchemy metadata (`Base.metadata.create_all`), not by replaying Alembic migrations, so migrations are not exercised by the suite.

**Two session fixtures.** `async_session_db` is the autouse default: the test runs inside an outer transaction that is rolled back at the end, which is fast and needs no cleanup. The code under test writes through its unit of work, whose blocks run on the same connection with `join_transaction_mode="create_savepoint"`: each block's commit releases a savepoint, so the test sees the rows and they still disappear at the end. Since those writes go through other sessions, the test session reloads rows on every SELECT (`populate_existing`) instead of serving what it cached. `async_session_trans` is for the rare test where real commit semantics matter (the unit of work itself); it commits for real and cleans up with `TRUNCATE ... RESTART IDENTITY CASCADE`, which is slower.

**WireMock for the external APIs.** `docker-compose.yml` starts one WireMock container for Spotify, which also answers for Google's login, and one for OpenRouter, with stub assets under `tests/assets/wiremock/`. A small `WireMockContext` creates per-test mappings and deletes them on exit, and resets scenario state when scenarios were used. Adapter tests therefore exercise real HTTP, retries and header handling.

**Parallelism without WireMock races.** WireMock is a shared mutable resource: a one-off stub created by one test can match a request from another test running on a different worker. Tests that use it are marked `@pytest.mark.wiremock("spotify")` or `("openrouter")` (or both). A collection hook in [`tests/conftest.py`](https://github.com/ychab/museflow/blob/main/tests/conftest.py) groups tests by server using union-find: if any test uses both servers, the two servers merge into one group transitively. Each group becomes one `xdist_group`, which `--dist=loadgroup` pins to a single worker so its tests run serially. The rest of the suite still runs fully parallel (`-n auto`). The history of this fix (a per-ID cleanup first, then the union-find grouping) is in the git log; the mechanism is documented in the hook's docstring.

**A real Celery worker.** The worker tests start the application's own worker, `celery --app
museflow.infrastructure.entrypoints.worker.main worker`, in a process of its own, as Docker Compose does: its
configuration, its signals and the opening of its `Wiring` run for real. Only the tasks are stubs
([`stub_tasks.py`](https://github.com/ychab/museflow/blob/main/tests/integration/infrastructure/entrypoints/worker/stub_tasks.py)),
made to succeed, fail, or wait to be killed, so that the delivery settings are proven apart from the real tasks.
`CeleryWorker` is the harness that starts, pings, stops, kills it and reads its logs. Each test process gets a
RabbitMQ virtual host of its own, as it gets a database: parallel tests never take each other's messages, and the
worker of `make up` (on the default virtual host) never sees them, so the worker tests need no xdist group. Coverage
follows the worker into its processes (`patch = ["subprocess", "fork", "_exit"]`).

**A worker only where Celery is what the test proves.** A worker costs a few seconds per test to start and stop, the
test itself a fraction of a second. So a test of a task starts one for its happy path and for what only Celery shows
(routing, retries, dead letters, a lost process); the rest of what the task does (a resume, a guard, its files) calls
its `*_work` coroutine in the test, through the `worker_wiring` fixture, on the test database.

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {
      "id": "py",
      "name": "pytest",
      "sub": "test process (gw0)",
      "color": "indigo"
    },
    {
      "id": "mq",
      "name": "RabbitMQ",
      "sub": "vhost test_museflow_gw0",
      "color": "amber"
    },
    {
      "id": "main",
      "name": "Celery worker",
      "sub": "main process, started by CeleryWorker",
      "color": "teal"
    },
    {
      "id": "child",
      "name": "Child process",
      "sub": "prefork: runs the task",
      "color": "green"
    },
    {
      "id": "db",
      "name": "PostgreSQL",
      "sub": "database test_museflow_gw0",
      "color": "grey"
    }
  ],
  "steps": [
    {
      "phase": "Once per test process (session start)"
    },
    {
      "from": "py",
      "to": "mq",
      "text": "Creates the virtual host <code>test_museflow_gw0</code> through RabbitMQ's HTTP API: deletes a leftover, creates it, grants the permissions",
      "detail": "fixture <code>broker_url</code>"
    },
    {
      "note": "py",
      "text": "Points <code>celery_app</code> at it: the test's <code>.delay()</code> calls publish there",
      "detail": "monkeypatched <code>celery_app.conf.broker_url</code>"
    },
    {
      "from": "py",
      "to": "db",
      "text": "Creates the test database and its tables",
      "detail": "fixtures <code>async_engine</code>, <code>database_uri</code>"
    },
    {
      "phase": "Before each test: the worker fixture"
    },
    {
      "from": "py",
      "to": "main",
      "text": "Starts <code>python -m celery --app …worker.main worker</code> in a process of its own, as Docker Compose does, on the virtual host and the test database",
      "detail": "<code>CeleryWorker.start()</code>: <code>--include stub_tasks</code>, <code>--concurrency 1</code>, logs to a file of <code>tmp_path</code>"
    },
    {
      "from": "main",
      "to": "mq",
      "text": "Connects, declares the dead-letter queue and both task queues, consumes",
      "detail": "signal <code>worker_init</code>, <code>task_queues</code>"
    },
    {
      "from": "main",
      "to": "child",
      "text": "Forks a child process"
    },
    {
      "from": "child",
      "to": "db",
      "text": "Opens its event loop and its <code>Wiring</code>: a pool of connections to the test database",
      "detail": "signal <code>worker_process_init</code> → <code>open_process()</code>"
    },
    {
      "from": "py",
      "to": "main",
      "text": "Pings the worker through RabbitMQ until it answers: it is ready",
      "detail": "<code>celery_app.control.ping</code>, retried by tenacity, 30 s at most"
    },
    {
      "phase": "The test: test__task__nominal"
    },
    {
      "from": "py",
      "to": "mq",
      "text": "<code>create_user_task.delay(email)</code> publishes a message to <code>museflow.batch</code>"
    },
    {
      "from": "mq",
      "to": "main",
      "text": "Delivers the message"
    },
    {
      "from": "main",
      "to": "child",
      "text": "Hands the task to the child"
    },
    {
      "from": "child",
      "to": "db",
      "text": "<code>run_task</code> → use case <code>create_user</code> → commit"
    },
    {
      "from": "main",
      "to": "mq",
      "text": "Acknowledges the message, the task over",
      "detail": "<code>acks_late</code>"
    },
    {
      "from": "py",
      "to": "db",
      "text": "Reads the database every 0.2 s until the user shows up (30 s at most)",
      "detail": "<code>async_session_trans</code>: the task committed for real, which no end-of-test rollback undoes; this session truncates the tables instead"
    },
    {
      "note": "py",
      "text": "The user exists: the test passes",
      "style": "done"
    },
    {
      "phase": "After each test"
    },
    {
      "from": "py",
      "to": "main",
      "text": "SIGTERM: a warm shutdown, as <code>docker compose stop</code> asks (a cold one may hang on a task still ending)",
      "detail": "<code>CeleryWorker.stop()</code>"
    },
    {
      "from": "child",
      "to": "db",
      "text": "Closes its <code>Wiring</code> and its pool",
      "detail": "signal <code>worker_process_shutdown</code> → <code>close_process()</code>"
    },
    {
      "note": "py",
      "text": "Prints the worker's logs, which pytest shows for a failed test only; truncates the tables"
    },
    {
      "phase": "Session end"
    },
    {
      "from": "py",
      "to": "mq",
      "text": "Deletes the virtual host, its queues with it"
    }
  ]
}
</script>
</div>

The other tests change the middle only:

| Test | What happens | What it proves |
|---|---|---|
| `transient_error__retried` | The task raises `ConnectionError` on its first run | Retried after a backoff, then succeeds |
| `error__dead_lettered` | The task raises `ValueError` | Rejected without a retry, moved to `museflow.dead_letter`, read there with kombu |
| `worker_killed__redelivered` | The test kills the whole worker (`killpg`, SIGKILL) mid-task, then starts a second one | The unacknowledged message is redelivered to the second worker |
| `process_killed__retried` | The test kills the child process only, as the out-of-memory killer would | The worker forks another child and retries the task (`WorkerLostError`) |
| `default__batch_queue`, `playlist__interactive_queue` | A worker of one queue only (`--queues`) | The task is routed to its queue |

**Markers for what must not run by default.**

| Marker | Behaviour |
|---|---|
| `spotify_live` | Hits the real Spotify API; skipped unless `--spotify-refresh-token` is passed |
| `openrouter_live` | Hits the real OpenRouter API; skipped unless `--openrouter-live` is passed. Spends real money |
| `s3_live` | Writes then deletes a few bytes in the real bucket of `.env`; skipped unless `--s3-live` is passed |
| `slow` | Skipped unless `--slow` is passed (registered; no test currently uses it) |
| `wiremock(*servers)` | Grouping marker described above |

The live tests are a deliberate manual step, never part of `make test` or CI.

**Time.** `time-machine` freezes the clock through a `frozen_time` fixture where timestamps matter.

## The offline stack of a client's e2e tests

```mermaid
flowchart TB
    browser["Browser of the e2e tests<br/>app on 127.0.0.1:3000"]
    proxy["proxy :8010"]
    stack["API, workers, relay<br/>PostgreSQL, Redis, RabbitMQ"]
    wiremock["WireMock :8090<br/>/spotify, /google, /openrouter, /push"]
    mailpit["Mailpit :8035"]
    browser -->|API calls| proxy --> stack
    browser -->|opens authorization_url,<br/>Google's page| wiremock
    stack -->|token, search, playlists, LLM, push| wiremock
    stack -->|emails| mailpit
    browser -->|reads the links| mailpit
```

A web client runs its e2e tests against the real stack at the backend's commit it pins, with no external call:
`make e2e-up` starts it, `make e2e-down` stops it and drops its data. It is a compose project of its own
(`-p museflow-e2e`, the override [`e2e/compose.yml`](https://github.com/ychab/museflow/blob/main/e2e/compose.yml)):
its containers, volumes and network never touch the development stack's, and `make down` or the backend's tests
leave it running. Only its three ports above are published on the loopback. A client on another origin or other ports
sets them in the environment of `make e2e-up` (see the compose file).

- **No way out.** The network of the app is `internal`: a call that no stub answers fails instead of reaching the real
  service. Nor does the developer's `.env` reach it; its settings are public values for fictional data.
- **One WireMock for every outside service.** Spotify answers under `/spotify`, OpenRouter under `/openrouter`, on
  WireMock's HTTPS port as its setting requires, and the push service under `/push`, the only one allowed: a real
  browser's subscription is refused. The browser opens the authorize page on the host's port, which redirects it to
  `redirect_uri` with the code `e2e-authorization-code` and the state echoed. The API exchanges the code inside the
  network, which the two settings `SPOTIFY_AUTH_ENDPOINT` and `SPOTIFY_TOKEN_ENDPOINT` already allow.
- **Google's page is a stub too**, which the client opens in place of the real one: `/google/auth`, with the client ID
  `e2e-google-client-id`. The API exchanges the code at `GOOGLE_TOKEN_ENDPOINT`, inside
  the network. Each login is a new Gmail user, so a new account.
- **One fictional world**, under `e2e/`, apart from the integration tests' stubs: the tracks of the streaming history
  archive (`assets/streaming-history.zip`) are the ones `assets/enrichment.sql` tags, and the advisor's artists are
  the ones the search stubs find, so the discovery playlist is always the same ten tracks.
- **The tags without an LLM.** `make e2e-enrich` writes them in SQL, straight into the database of the stack, once
  the history is imported: it tags only the tracks already there. The enricher's stub answers with no
  tag, so that the worker, which enriches the tracks brought in, never races with them.
- **The journey as proof.** `make e2e-journey` runs a user's first journey through the API, as a client would
  ([`e2e/journey.py`](https://github.com/ychab/museflow/blob/main/e2e/journey.py)): register through Mailpit, connect
  Spotify, subscribe a device, import, decrypt the notification received, tag, build a profile, create a discovery
  playlist, then check its tracks and their album covers; another user then logs in with Google. A change of an
  adapter that the stubs no longer follow fails it here, before a client meets it.

## Static analysis

| Tool | Role | Configuration |
|---|---|---|
| Ruff | Lint and format, line length 119 | Rule sets `E F I UP B PERF FURB` plus `S101` and `W505` (length of comments and docstrings) (no `assert` outside tests); isort with one import per line and custom sections (FastAPI, Pydantic, SQLAlchemy grouped separately) |
| mypy | Static typing over `museflow`, `tests` and `e2e` | `strict = true`, Pydantic plugin on, Python 3.15 target |
| deptry | Unused, missing and transitive dependency detection | `asyncpg` allow-listed as a driver loaded by SQLAlchemy |
| import-linter | Architecture contracts over the import graph, transitive imports included | Seven contracts in `pyproject.toml`: the hexagonal layers (infrastructure → application → domain), no framework in `domain`, no infrastructure framework in `application` (Pydantic allowed for input schemas, no `pathlib`), adapters independent of entrypoints, resources free of adapters and entrypoints, the wiring free of entrypoints, API, CLI and worker independent of each other |
| pre-commit | Runs the above plus hygiene hooks (merge-conflict markers, YAML / TOML / JSON validity, trailing whitespace, debug statements) | `.pre-commit-config.yaml` |

`make lint` formats and checks locally; `make lint-check` is the non-mutating variant used in CI.

For Claude Code sessions, a `PostToolUse` hook ([`.claude/hooks/ruff.sh`](https://github.com/ychab/museflow/blob/main/.claude/hooks/ruff.sh)) formats and lints each Python file right after it is edited, and feeds the remaining errors back to the agent, which fixes them before moving on. It is a convenience on top of the checks above, not a replacement: unused imports are left to `make lint` (an import added in one edit is often used in the next), and other agent tools get the same guarantees from pre-commit and CI.

## Continuous integration

| Workflow | Trigger | What it does |
|---|---|---|
| [`ci.yml`](https://github.com/ychab/museflow/blob/main/.github/workflows/ci.yml) | Push to and pull requests on `main`, push of a `v*` tag | Install `uv` (version pinned) and Python 3.15, `make install-deps`, `make lint-check`, `make test` (starts PostgreSQL, RabbitMQ, Redis, both WireMock containers, Mailpit and Garage, runs the suite with the 100% gate), upload `coverage.xml` and `junit.xml` to Codecov |
| [`docs.yml`](https://github.com/ychab/museflow/blob/main/.github/workflows/docs.yml) | Changes under `docs/`, `zensical.toml` or dependency files | Builds this site with `make docs-build` (strict, so broken links and references fail the build); on `main`, deploys to GitHub Pages |

A pull request that changes only `docs/`, `.claude/` or Markdown files skips the lint, the tests and the image build: the `changes` job of `ci.yml` decides. Of these, only `deptry` reads the scripts of `.claude/`, and the pre-commit hook already runs it on each commit. A push on `main` always runs everything.

A pull request builds the `Dockerfile` in the `image-build` job of `ci.yml`, with no right to publish. Once the tests pass, a push also runs the `image` job, which publishes it to `ghcr.io/ychab/museflow`. A push on `main` is tagged `main-<run number>-<short sha>`, which Flux sorts by run number to find the newest; a `v*` tag is tagged with its version (`4.1.0`). There is no `latest`: a tag that moves would hide what is deployed.

A recurring maintenance cost is visible in the history: dependency bumps regularly require code adaptations (for example commit `fix: adapt codebase to bumped dependencies`), which is the price of a 100% gate on fast-moving libraries and also what makes the bumps safe to merge.

## Dependency updates

[Renovate](https://docs.renovatebot.com/), a GitHub app configured by [`renovate.json`](https://github.com/ychab/museflow/blob/main/renovate.json), opens the update PRs: no
workflow of ours, and no token on GitHub.

```mermaid
flowchart TB
  bot(["Renovate"]) --> kind{"What changes?"}
  kind -- "minor or patch" --> checks{"Checks of the PR pass?"}
  kind -- "major, Python,<br/>lock file" --> you(["Merged by hand"])
  checks -- "yes" --> auto(["Merged by the bot"])
  checks -- "no" --> open(["Stays open until fixed"])
```

It covers the Python dependencies (`pyproject.toml` and `uv.lock`), the actions, the images of the `Dockerfile` and of
the Compose files, `uv` and the pre-commit hooks. Updates come on Friday evening, once a version is 7 days old, and the
lock file is refreshed monthly. The Python and uv versions of the image are set in the `Dockerfile` only.

The bot merges once every check of the PR passes, the docs build included when it runs, not only the one `main`
requires. Accepted risks:

- A deprecation fails no check, as that would block the bot's PRs: the gates of `/pre-pr` list the warnings of the
  tests, so one is only read at the next ticket.
- The e2e stack is in no check, nor do the tests start nginx or the telemetry container: they serve development only,
  and a break shows at the next use.
- The 7 days may not cover a transitive dependency that `uv` resolves: hence the lock file is merged by hand.
- A merge on `main` publishes an image, the bot's included.
- The actions are named by tag, not by commit: a tag moved upstream runs at once, with no PR nor 7 days.

**Security fixes** come from GitHub's *Dependabot alerts*, which only detect: Renovate reads them and opens the fix
without waiting for Friday nor the 7 days, merged under the same rules.

**Install**, once, after `renovate.json` is on `main`:

1. In the repository, *Settings > Advanced Security*: enable *Dependency graph* and *Dependabot alerts*, and leave
   *Dependabot security updates* off.
2. Open <https://github.com/apps/renovate>, add this repository to the ones the app can access, and check that it may
   read the Dependabot alerts. It writes code, PRs and workflow files: it is trusted like a collaborator.
3. It creates the *Dependency Dashboard* issue; ticking an update there opens its PR without waiting.

**Check a change** of `renovate.json`, once committed: the first command validates it, the second lists the updates it
finds and writes nothing. Without a GitHub token it skips what comes from GitHub (actions, hooks, uv). Both run on a
copy of the committed files, out of reach of your `.env`.

```sh
copy=$(mktemp -d) && chmod 755 "$copy" && git archive HEAD | tar -x -C "$copy"
docker run --rm -v "$copy":/repo:ro -w /repo renovate/renovate:latest renovate-config-validator --strict
docker run --rm -v "$copy":/repo:ro -w /repo -e RENOVATE_CONFIG_FILE=/repo/renovate.json -e LOG_LEVEL=debug \
  renovate/renovate:latest renovate --platform=local
```
