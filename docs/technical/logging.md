# Logging and output

A command talks to two readers: the person at the terminal, who wants a result and to follow a long run, and the
developer or the log aggregator, who wants to know what happened and why. MuseFlow keeps them apart: one stream each,
one option each, and one handler per kind of reader.

## Two streams

| Stream | Carries | Why |
|---|---|---|
| **stdout** | The results only: the tables, the playlist created, the profile, the JSON of `taste view`, the LLM cost line | A result can be piped or redirected (`museflow taste view --name main > profile.json`) |
| **stderr** | The logs, the progress display, the warnings and errors | Diagnostics never end up in a redirected result |

The logging handlers and the progress display share one Rich console on stderr (`console_stderr` in
`infrastructure/config/loggers/setup.py`): a log line prints above the live progress line instead of breaking it.

## Handlers

Chosen with `--log-handlers` on the CLI (repeatable) or the settings `MUSEFLOW_LOG_HANDLERS_CLI`,
`MUSEFLOW_LOG_HANDLERS_API` and `MUSEFLOW_LOG_HANDLERS_WORKER`:

| Handler | Output | For |
|---|---|---|
| `console` (default) | Plain text with the time, level and code location: `[2026-11-16 15:40:53] DEBUG [museflow.application.services.discovery.get_unknown_artist_tracks:101] Artist tracks: 12 found, …` | Servers and CI logs: the location points at the code |
| `rich` | Colours and the time, no location; enables the animated progress line (spinner, bar, time left) | The terminal |
| `json` | One JSON object per line, `extra` included (see below); the progress display is silenced | A log aggregator (API and workers in production, CLI run by cron) |
| `null` | Nothing | Tests |

The levels come from `--log-level` / `-l` (CLI) and the settings `MUSEFLOW_LOG_LEVEL_CLI`, `MUSEFLOW_LOG_LEVEL_API`,
`MUSEFLOW_LOG_LEVEL_WORKER` (`INFO` by default: a job's progress goes there) for the `museflow` loggers, `MUSEFLOW_LOG_LEVEL_THIRD_PARTY` for the libraries. Two libraries stay at `WARNING`
whatever the setting: from `INFO`, `sqlalchemy.engine` logs the SQL with its parameters (tokens, password hashes) and
`httpx` every URL with its query string. The uvicorn access logs, one line per request, follow
`MUSEFLOW_LOG_LEVEL_THIRD_PARTY` too, `INFO` shows them, except the container checks' calls of `/health`, every few
seconds from the loopback (nginx leaves them out of its log too). The containers of `make up` get the levels of the API, the
workers and the libraries from the shell or `.env`, as `make run` does; `.envrc` sets the workers to `DEBUG` in
development.

### The JSON line

```json
{"timestamp": "2026-11-16T15:40:53.123+00:00", "level": "DEBUG", "logger": "museflow.application.services.discovery", "function": "get_unknown_artist_tracks", "line": 101, "message": "Artist tracks: 12 found, 10 by the artist, 4 unknown (2/3 artists left)", "extra": {"found": 12, "matched": 10, "unknown": 4, "artists": 2}}
```

- `timestamp` in UTC, ISO 8601 with milliseconds.
- `extra` holds the data the code passed with `extra={...}`, nested under its own key so that it never clashes with a
  field of the line; it is absent when there is none. A value JSON cannot hold (a UUID, a `Decimal`) is written as
  its string.
- `exception` holds the traceback of a `logger.exception(...)`.
- `trace_id` and `span_id` name the span the line was written in, when [tracing](#traces) is on: a backend joins the
  logs of a request to its trace on them.

With `json` on the CLI, stderr carries JSON lines only: the progress display stays silent, and the results still go
to stdout. One known limit: the error messages the commands print themselves (`Error: …`, `User not found …`) stay
plain lines on stderr, which an aggregator ingests as raw text.

## Writing a log

- `logger = logging.getLogger(__name__)`. Levels: `ERROR` unrecoverable, `WARNING` handled but unexpected, `INFO`
  milestones only, `DEBUG` the flow.
- **The message stands alone.** `console` and `rich` never print `extra`, so a warning carries its context (status
  code, step, track) in its text.
- **`extra` for the data worth querying** (IDs, counts, costs): only the `json` handler ships it, to be filtered or
  summed in an aggregator.
- **Never a secret**: log IDs, never tokens or passwords.
- In an `except` block, the traceback carries an unexpected error: `logger.exception(...)`, or
  `logger.warning(..., exc_info=True)` when the run goes on; the message gives the context. An expected error that
  its message explains (a rate limit, a rejected query) logs no traceback.

## `--verbose` is not `DEBUG`

| | `--verbose` | `DEBUG` logs |
|---|---|---|
| Reader | The user who wants to understand a result | The developer looking for a cause |
| Set by | An option of the commands that have details to show | The environment (`-l DEBUG`, settings) |
| Source | The progress events and the results | `logger.debug(...)` in the code |
| Shows | The LLM usage per step and model; for `playlist discover` / `explore`, the artists, searches and picks of each attempt | The flow: catalogue queries, each track excluded and why, the LLM replies |

A detail the user needs never hides in a `DEBUG` line, and a `--verbose` detail never only repeats a log.

The terminal output reads in blocks: a step with its details, a panel, a table, the cost line. One blank line sets a
block apart from the next, never inside one, never two in a row. Log lines print between the blocks as they come.

## Traces

A request to the API that queues a job runs in three of our processes, RabbitMQ between them: the API, the relay and
a worker. A trace follows it through all three, one span per step, so that a failed job leads back to the request that queued it
(#269).

```mermaid
flowchart TB
    R["POST: span of the API"] --> J["museflow_job row<br/>its traceparent saved"]
    J --> P["relay: span of the publish<br/>under the job's traceparent"]
    P --> M["task message<br/>traceparent in its headers"]
    M --> W["worker: span of the task"]
    W --> C["spans of its SQL<br/>and HTTP calls"]
```

- **The outbox would break the trace.** The API never publishes: the relay, another process, reads the job from the
  database. The W3C `traceparent` of the request is saved with the job, and the relay publishes the task under it;
  Celery carries it on in the message headers.
- **Instrumented, not written.** OpenTelemetry's instrumentations of FastAPI, SQLAlchemy, httpx and Celery make the
  spans: no use case knows a trace. The CLI has none: an admin tool, run by hand, whose logs suffice.
- **Off by default** (`MUSEFLOW_TRACING_ENABLED`): the tests and a host process pay nothing. Where the spans go comes
  from the standard `OTEL_*` variables, which every backend speaks: the code never names one.
- **Nothing private leaves in a span.** The SQL is recorded without its parameters, the URLs of the API and of the
  providers without their query (a search names artists), and Redis, whose keys hold emails and addresses, is not
  traced. Accepted risk until #411: a task failing on a provider call records its exception, whose chained error
  names the URL with its query; the collector of production will scrub it.
- **A trace starts at the proxy**, which drops the trace headers a client sends: a client would otherwise choose the
  trace ID of the logs, whether its request is sampled, and the baggage sent on to the providers.

In development, `make up` turns them on and its Jaeger receives them: its page shows each trace on a timeline,
http://127.0.0.1:16686. A backend for production is #411.
