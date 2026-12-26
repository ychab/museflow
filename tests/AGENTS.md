# Testing guidelines

Tests are the **contract with our users**: clean, clear and easy to maintain, not just 100% coverage.

## Philosophy
- **100% branch coverage** is mandatory.
- **Integration tests** are the primary focus: full flows with a real DB, WireMock, and Garage for the S3 bucket.
- **Plain over DRY** (DAMP: descriptive and meaningful phrases): a test reads top to bottom on its own, arrange, act,
  assert. Share the arrange only (factories, fixtures named after what they give); write the act and the asserts out
  in each test, even when repeated. A helper never hides a condition, a branch or the value asserted. Unlike the
  source code, where a rule lives in one place, a test is factored last: an indirection costs the reader more than
  the repetition costs the writer.
- **Unit tests** fill gaps: error branches and edge cases hard to reach via integration.
- **Do not mirror happy paths**: if integration covers the nominal flow, no unit test for the same.
- **Coverage is measured on the whole suite**: no dedicated test for a line another test already runs, nor to check a
  third-party library's behaviour.
- **Error paths** go where the error comes from:
  - an error our code decides (user not found → raise) belongs in a unit test, with `AsyncMock` repositories, even
    when an integration test also runs through it;
  - an error produced by the database or an external API (constraint violation, WireMock 4xx) belongs in an
    integration test: a mock would only assert our assumption about it.
  No fake (in-memory) repositories.
- **A unit test whose coverage an integration test contains is a mirror**: remove it. If it asserts something the
  integration test doesn't (an argument passed, a batch size), move the assertion into the integration test, on the
  observable outcome, first. Measure with `--cov-context=test` (issue #92).
- **All test code is typed**: fixtures, functions, factories, helpers.
- **No inner imports** in test functions: all imports at module level.
- A failing test is fixed in the test, never by bending the source; if the source is wrong, fix it on purpose.
- If an assertion must loop, put an identifier in its message:
  `assert item.active, f"Item {i} (id={item.id}) failed"`.

## File mirror
A test file mirrors its source file, never consolidated. A source file needs none when the rest of the suite already
covers it (ports, inputs, models, exceptions):
```
museflow/application/use_cases/user_create.py
→ tests/unit/application/use_cases/test_user_create.py
→ tests/integration/application/use_cases/test_user_create.py
```

## Naming
- **Classes:** `Test<Subject>`, named after what they test (`TestTrack`, `TestCreateUserUseCase`); CLI commands follow
  [CLI commands](#cli-commands).
- **Tests:** `test__<part>__<part>`: parts separated by a double underscore, from the general to the specific (method
  or field, then condition, then outcome), words within a part by a single underscore:
  `test__update_email__already_exists`, `test__make_api_call__retry__rate_limit__without_header`.
- `test__nominal` for the happy path; when a class covers several methods, `test__<method>__nominal`.

## Fixtures
- Place a fixture as close to its use as possible: class, then module, then `conftest.py`.
- What several tests set up (a row, a stored file) is a fixture, its variants through `request.param`: the
  attributes it builds with, even many, read well indented in the `parametrize` (`[{"status": JobStatus.RUNNING}]`).
  A read made after the act sits in each test; a wait for another process may be a private method of the class
  (see [Factories](#factories)), never a module function: the reader stays in the test.
- A fixture is named after what it returns, as in the [naming table](../AGENTS.md#naming): `job` the entity, whether
  its row is stored (`create_async(...).to_entity()`) or only built (`build()`); `job_db` the SQLAlchemy model, when
  the test reads it as a row (a column the entity lacks, a `refresh`); `job_in` an input.
- `scope="session"` for expensive shared setup (DB engine, test DB, logging); `scope="function"` (default) for
  anything that touches state. `autouse=True` only when every test in scope needs it.
- `request.param` for parametrized fixtures, never module-level `_make_*` helpers.
- `async_session_db` (rolled back at the end) by default; `async_session_trans` (real commits, TRUNCATE cleanup) only
  to test commit behaviour.
- A deleted row is checked with a `select`, never with `session.get`: the identity map answers the object the session
  already holds, without asking the database.
- Use cases get `uow` (integration: each block runs in a savepoint of the test transaction) or `mock_uow` (unit: its
  repositories are the `mock_*_repository` fixtures; `mock_uow.block_open` tells whether a remote call ran inside a
  block).
- **Never `with mock.patch(...)` inside a test**: always a `pytest.fixture`.
- `mock.AsyncMock` for async ports, `mock.Mock` for sync ones.
- A fixture is named after what it does to the patched callable: `mock_<name>` replaces it, `spy_<name>` wraps it
  (`wraps=`) so the real code still runs and the call is recorded. A fixture defined in a test class may name its
  role instead (`mock_use_case`): the class already says which one.
- Mocks and spies belong in unit tests. An integration test asserts the observable outcome (result, rows, requests
  received by WireMock); when a value only shows as an argument passed, test its source where it is produced (e.g. the
  repository) and the forwarding in a unit test. Exceptions, mocked in integration too:
  - what an integration test can't run: terminal input (`typer.prompt`), a real device (`play_track`), the logging
    setup;
  - the use case called by a CLI command's integration `TestXLogic`: that test checks the real wiring (user and token
    loaded from the database), and relies on the use case's own integration tests for the rest.
- Assert logs with `caplog` (e.g. `with caplog.at_level(logging.ERROR), pytest.raises(SomeError):`), never by patching
  the module `logger`.

## CLI commands
Each command has 3 unit classes (`TestXParserCommand`, `TestXCommand`, `TestXLogic`) and 1 integration `TestXLogic`
(happy path only). Canonical: `tests/unit/infrastructure/entrypoints/cli/commands/users/test_update.py`. A logic
with no branch of its own gets no unit `TestXLogic`: the integration one covers it.
- `X` is `<Group><Command>`, like the production names: `TestPlaylistHistoryLogic` tests `playlist_history_logic`
  (`museflow playlist history`), patched by the fixture `mock_playlist_history_logic`.
- `TestXParserCommand`: Typer parsing only; `TestXCommand`: the callback (output, try/except), with `*_logic` mocked;
  `TestXLogic`: the logic branches, with a `TARGET_PATH` class attribute pointing to the command module.
- Error paths (user not found, …) belong in the unit `TestXLogic`, not in the integration one.

## Factories
- `DataclassFactory` → domain entities, `TypedDictFactory` → TypedDicts, `ModelFactory` → Pydantic,
  `SQLAlchemyFactory` → DB models.
- Never a helper, at module level or as a method of the test class (`_make_*`, `_get_*`, `_run`): the arrange comes
  from a factory or a fixture (`request.param` when it varies), the act and the read back of the asserts are written
  in each test. The one exception waits for what another process does, a polling loop under a timeout
  (`_wait_for_user`): it hides a loop, never a value. A missing factory is added to `tests/unit/factories/`.
- `__set_relationships__ = False` on SQLAlchemy factories; `__use_defaults__ = True` on `DataclassFactory` subclasses
  (entity defaults such as `fingerprint = ""` are kept); `__set_as_default_factory_for_type__ = True` on
  `TypedDictFactory` subclasses, never `Use(ChildFactory.build)` on a nested `TypedDict` field or a list of them:
  polyfactory turns a `dict` given for it into build parameters, which `Use` drops; `__allow_none_optionals__ = False`
  on *Update* input factories.
- Don't override what polyfactory generates (UUIDs, fields with defaults); set only realistic values (names, emails)
  or values the test depends on.
- Polyfactory applies only the constraints of the class it builds: a Pydantic `Field` (`ge`, `max_length`), a column's
  type, length and nullability. It reads no `__post_init__`, no `CHECK`, nothing of another layer: a nullable column
  without a default gets `None` or any value of its type.
- A rule lives in its layer first (the entity's `__post_init__`, the input or DTO `Field`), never in a factory to make
  up for its absence. A factory sets a field its class can't constrain: a rule of another layer (a model's `score`,
  ranged by the entity), fields that go together (a checkpoint), or `None` when that is the realistic value; a comment
  says which rule. A test sets every value it asserts, never trusting a draw (#111).
- Never bound a field to fit its column: `SQLAlchemyFactory` already reads the column limits (`String` length,
  `Numeric` precision). A `DataclassFactory` knows no column: bound only a field whose generated value breaks a save
  (an unbounded `Decimal`), with a comment saying why.

## Worker
The worker's integration tests start a real Celery worker in a process of its own, on a RabbitMQ virtual host per
test process and on the test database: its tasks commit, so the test reads with `async_session_trans`. The virtual
host keeps each xdist process apart, as the test database does: the worker tests need no xdist group. Next to them,
in `tests/integration/infrastructure/entrypoints/worker/`:
- `celery_worker.py`: `CeleryWorker`, the harness that runs the worker (`celery worker`, prefork), kills it, reads
  its logs;
- `stub_tasks.py`: stub tasks, loaded by the test workers only (`--include`), that prove the Celery setup itself
  (retries, dead letters, a lost worker, routing): a real task is tested on what it does, never bent to fail on
  demand;
- `conftest.py`: the `worker` fixture, for a test that needs a worker, and `worker_wiring`, for a test that calls
  a task's `*_work` coroutine itself; `broker_url` (the virtual host) and `broker_connection` sit in
  `tests/integration/conftest.py`, for any test that publishes.

A worker costs seconds per test, its work a fraction of one: each test of a task picks its level by what it proves.

| Level | For |
|---|---|
| A real worker (`worker`), in `Test<Task>Task` | The happy path of each task, end to end, and what only Celery shows: routing, retries, dead letters, a lost worker or process |
| The `*_work` coroutine called in the test (`worker_wiring`), in `Test<Task>Work` | The rest of what the task does: a resume, a guard, its files; on the real database, WireMock if the task calls it |
| A unit test | The errors our code decides, as anywhere else |

Coverage measures those processes too (`patch` in `[tool.coverage.run]`), except one that the test kills.

## Running the tests
- Run pytest by hand from a shell that sourced `.claude/scripts/env.sh`, not `.envrc` alone: the script follows the
  port the database container publishes.
- WireMock reads its stubs at start only: after a stub of `tests/assets/wiremock/` changes, send
  `POST /__admin/mappings/reset` to the container that serves it (`museflow-wiremock-spotify` or
  `museflow-wiremock-openrouter`) before the tests.

## Markers
- `@pytest.mark.slow`: skipped by default, run with `--slow`.
- `@pytest.mark.spotify_live`: requires `--spotify-refresh-token`, hits real Spotify.
- `@pytest.mark.s3_live`: requires `--s3-live`, hits the real bucket of `.env`.
- `@pytest.mark.openrouter_eval`: requires `--openrouter-eval`, pays for real calls. An eval (`tests/evals/`) scores
  the answers of a model and prints a table, it never fails on a score; its scoring code is tested in
  `tests/unit/evals/`. Its reference tracks are public and well known, never from a real library.
- `@pytest.mark.wiremock`: required on any integration test using WireMock, on its class when all of them do (prevents
  xdist flakiness): a marked test runs in the serial group, so a test that never calls WireMock goes unmarked.

## Dead End Protocol
After 3 failed fix attempts on the same problem (one attempt: run, form a hypothesis, fix, run again), stop and report:

```
## Dead End — <test or file name>

### Attempts (3/3)
1. <what was changed> → <error>
2. <what was changed> → <error>
3. <what was changed> → <error>

### Root cause
<What blocks, and why another attempt would not get past it.>

### Options
**A — <most likely fix>**  <steps>
**B — <alternative>**  <steps>
**C — Skip for now**  `@pytest.mark.skip(reason="<short description>")`, with an issue
```

| Failure mode | Typical options |
|---|---|
| Assertion keeps failing | A) fix the source · B) update the expectation · C) skip, with an issue |
| WireMock stub mismatch | A) update the stub · B) add `@pytest.mark.wiremock` · C) record it again from the live API (the user runs it: a paid call) |
| DB or fixture error | A) fix the conftest chain · B) restart the containers (`make up-test`) · C) skip, with an issue |
| External library break | A) pin the former version · B) adapt to the new API · C) skip, with an issue |
