# Contributing

MuseFlow is a personal project and showcase, but it is set up so that a change can be made, checked and reviewed the same way each time. This page is the short version; the rules themselves live in [`AGENTS.md`](https://github.com/ychab/museflow/blob/main/AGENTS.md), with the testing rules in [`tests/AGENTS.md`](https://github.com/ychab/museflow/blob/main/tests/AGENTS.md) and the rules of a layer in the `AGENTS.md` next to its code.

## Setup

Requirements and step-by-step installation (Python 3.15, `uv`, Docker Compose, `direnv`, a Spotify developer app and an OpenRouter API key) are in the [README](https://github.com/ychab/museflow#readme). In short:

```bash
make install        # dependencies and pre-commit hooks
cp .env.example .env   # then fill in the secrets
make up-db          # PostgreSQL
make db-upgrade     # apply the schema
```

## Make targets

| Target | What it does |
|---|---|
| `make install` | Install dependencies and the pre-commit hooks |
| `make lint` | Ruff check and format, mypy, deptry, import-linter (mutating: applies fixes) |
| `make lint-check` | The same checks without modifying files; what CI runs |
| `make test` | The full suite with the 100% branch gate (starts PostgreSQL, RabbitMQ, Redis, both WireMock containers, Mailpit and Garage, stops them afterwards) |
| `make test-unit` | Unit tests only; needs no containers |
| `make test-integration` | Integration tests (real PostgreSQL, RabbitMQ, Redis, WireMock, Mailpit, Garage) |
| `make up`, `make up-db`, `make up-broker`, `make up-redis`, `make up-wiremock`, `make up-mailpit`, `make up-garage`, `make up-telemetry`, `make down` | Docker Compose services: `make up` starts the app behind its nginx proxy (8000, the only port open to the network: the others listen on the loopback, for the host's tools and tests), two Celery workers (one per task queue), the relay, beat, the database, RabbitMQ and Redis, plus the development tools: Mailpit for the emails (http://127.0.0.1:8025) and Grafana for the traces and metrics (http://127.0.0.1:3001), [telemetry](observability.md) on. WireMock and Garage (a local S3 bucket), both of the profile `test`, start only for the integration tests. The processes of the app read the whole `.env`. The app takes `MUSEFLOW_JWT_SIGNING_KEY` and `MUSEFLOW_PROVIDER_TOKEN_ENCRYPTION_KEY` from `.env` (`openssl rand -hex 32` each, see `.env.example`), with no default: without them it refuses to start |
| `make e2e-up`, `make e2e-up-telemetry`, `make e2e-enrich`, `make e2e-journey`, `make e2e-ps`, `make e2e-logs`, `make e2e-down` | The offline stack of a web client's e2e tests, next to the development stack: see [Quality & testing](quality.md#the-offline-stack-of-a-clients-e2e-tests) |
| `make db-revision` | Create an Alembic migration |
| `make db-upgrade` / `make db-downgrade` | Apply or roll back migrations |
| `make docs-serve` | Serve this documentation locally with live reload, on port 8000: while the stack runs, `uv run zensical serve -a 127.0.0.1:8765` |
| `make docs-build` | Build the documentation in strict mode, as CI does |
| `make run` | Start the FastAPI dev server |
| `make run-worker` | Start a Celery worker on the host, consuming both task queues (starts the database and RabbitMQ first) |
| `make run-relay` | Start the relay on the host, which publishes the jobs the API records to the task queues |
| `make broker-queues`, `make broker-dead-letters`, `make worker-inspect` | Inspect the queues and their counters, read the dead-lettered messages (left in their queue), list the tasks the workers of `make up` run, hold and wait to retry |

Run `make help` for the full list.

## Branches and commits

- Work on a short-lived branch off `main`, named `<type>/<topic>` (for example `docs/overhaul`).
- Commits follow [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`, with an optional scope (`feat(llm): check the configured models against the OpenRouter catalog`). The convention has been used since the V2 line started in May 2026; earlier history uses free-form messages.
- Everything written for the repository is **in English**: code, comments, docstrings, log messages, CLI help, tests, commit messages and docs.
- Commits made with an AI assistant carry a `Co-Authored-By` trailer.
- Renovate opens the dependency update PRs; it merges the minor and patch ones once their checks pass, while a major, a new Python and the lock file refresh are merged by hand (see [Dependency updates](quality.md#dependency-updates)).

## Pull request checklist

- [ ] `make lint-check` passes: Ruff, mypy and deptry are clean.
- [ ] `make test` passes with **100% branch coverage**; every new branch is covered, error paths by unit tests with `AsyncMock`, flows by integration tests.
- [ ] New code follows the layering rule: nothing in `domain/` imports a framework; use cases receive ports, never build repositories or clients.
- [ ] A test file mirrors its source file under `tests/unit` and `tests/integration`, never consolidated; test code is fully typed and uses factories, not helper functions.
- [ ] Schema changes follow [`migrations/AGENTS.md`](https://github.com/ychab/museflow/blob/main/migrations/AGENTS.md) while in development: `initial.py` is regenerated, never a new revision, and the PR ships the upgrade SQL, naming any data it can't keep.
- [ ] Logs carry no secrets; user-facing output stays in the CLI callback, not in the `*_logic` function, except what an interactive prompt shows.
- [ ] `/pre-pr` has run: the gates, then the reviewers the diff calls for (conventions, tests, docs, security, performance).
- [ ] User-visible behaviour changes update the [user guide](../user-guide/index.md); structural changes update these technical pages.

## Working with Claude Code

The repository is configured for [Claude Code](https://claude.ai/claude-code), which reads [`AGENTS.md`](https://github.com/ychab/museflow/blob/main/AGENTS.md) natively. On top of it:

| Need | Use |
|---|---|
| Check a change and open its PR | `/pre-pr`: the gates, the reviewer subagents in parallel, the fixes, then the PR; a hook blocks a PR it did not validate |
| Change the database schema | `/schema-change`: `initial.py` regenerated, the upgrade SQL checked against a fresh schema |
| Clean up after a merge | `/post-merge`: back on the base, the branch deleted, the issues it closes closed |
| Review a diff on demand | ask for a reviewer by name: `code-reviewer`, `test-reviewer`, `docs-reviewer`, `security-reviewer`, `perf-reviewer` |

The human contributor stays responsible for every change: review the diff, run the checks, and decide. The full story and the reasoning are in [AI-assisted development](ai-assisted-development.md).

## Notes for tests that touch external APIs

Never add a test that calls the live OpenRouter or Spotify APIs, or a hosted bucket, to the default suite. Live tests are marked `openrouter_live` / `spotify_live` / `s3_live`, are skipped unless opted in, and cost money or use a real account. Use WireMock stubs under `tests/assets/wiremock/` and mark the class `@pytest.mark.wiremock("spotify")` or `("openrouter")` so parallel workers do not race on stubs.
