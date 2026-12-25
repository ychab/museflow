# Observability

What MuseFlow tells about itself once it runs: traces and metrics over OTLP, logs on stdout, all three in one Grafana. The code names
no vendor: OpenTelemetry is the contract, Grafana the backend, locally as in production
([museflow-infra#9](https://github.com/ychab/museflow-infra/issues/9)).

```mermaid
flowchart TB
    A["API, workers, relay"] -- "OTLP: traces, metrics" --> C["OpenTelemetry Collector"]
    A -- "JSON logs on stdout,<br/>in production" --> L["Loki"]
    C --> T["Tempo: traces"]
    C --> P["Prometheus: metrics"]
    T --> G["Grafana"]
    P --> G
    L --> G
```

- **Traces**: one request's path across the processes, [Distributed tracing](../system-design/distributed-tracing.md).
- **Logs**: what happened, in words, joined to the trace by its ID, [Logging & output](logging.md).
- **Metrics**: how much and how often, over time: what a dashboard draws and an alert watches. This page.

Traces and metrics are off by default (`MUSEFLOW_TELEMETRY_ENABLED`, one switch: a deployment wants both or neither).
The CLI sends neither: an admin tool, run by hand.

## Metrics

Three sources: the OpenTelemetry instrumentations give the generic ones with no code of ours; our code measures what
only MuseFlow knows; the services of the cluster expose their own, read by the collector.

| Metric | Type | Attributes | Source | What for |
|---|---|---|---|---|
| `http.server.request.duration` | Histogram (s) | route, method, status | FastAPI instrumentation | API latency and errors |
| `http.server.active_requests` | UpDownCounter | method | FastAPI instrumentation | Load |
| `http.client.request.duration` | Histogram (s) | host, method, status | httpx instrumentation | Spotify and OpenRouter latency and errors, retries included. Not the push services, [left out on purpose](../system-design/distributed-tracing.md#in-museflow) |
| `db.client.connection.count` | UpDownCounter | pool, state (idle, used) | SQLAlchemy instrumentation | A pool running dry |
| `flower.task.runtime.seconds` | Histogram (s) | task (the worker's host name dropped: it changes with every pod) | Celery instrumentation | Task duration, scheduled ones included |
| `museflow.job.ended` | Counter | kind, status, error code (`error.type`, on a failure only) | Ours: the worker, and the sweep for a stalled job | **Alert**: a job failed on `unexpected`, `unavailable` or `stalled` |
| `museflow.job.duration` | Histogram (s) | kind, status | Ours: the worker | A slower taste build |
| `museflow.job.wait` | Histogram (s) | kind | Ours: the worker | From the request to the start: a late relay, busy workers |
| `museflow.llm.cost` | Counter (USD) | step, model (the one that replied, a fallback included) | Ours: the LLM client, for each reply billed | The spend over time |
| `gen_ai.client.token.usage` | Histogram | token type (input, output), model | Ours: the LLM client, for each reply billed | Tokens per call |
| `museflow.llm.errors` | Counter | type (`error.type`) | Ours: the LLM client, for each call lost | **Alert**: OpenRouter credits exhausted (`credits_exhausted`) |
| `museflow.provider.rate_limited` | Counter | provider, source (`http_429`, `shared_limit`) | Ours: the Spotify client | The application's Spotify quota |
| `museflow.provider.rate_limit_wait` | Histogram (s) | provider | Ours: the Spotify client, for each call | Time spent waiting for the shared limit |
| `museflow.rate_limit.refused` | Counter | scope | Ours: the rate limiter | Logins, emails and account changes refused, per limit |
| `museflow.llm.self_heal` | Counter | step, outcome (`first_try`, `healed`, `exhausted`) | Ours: the self-healing of the LLM client | How often a model needs a second try |
| `museflow.email.sent` | Counter | purpose (one per message), outcome (`sent`, `failed`) | Ours: the email notifier | A failing SMTP relay blocks every registration |
| `museflow.enrichment.runs` | Counter | stop reason (`budget`, `deadline`, `completed`, `aborted`) | Ours: the worker | How often a user's budget cuts their enrichment short |
| `museflow.enrichment.tracks` | Counter | | Ours: the worker | Tracks enriched over time |
| Queue depth, dead-letter queue | Gauge | queue | RabbitMQ, read by the collector | **Alert**: a message dead-lettered |
| Connections, size | Gauge | | PostgreSQL (CloudNativePG) | |
| CPU, memory, restarts | Gauge | pod | Kubernetes | |

- **Names**: the OpenTelemetry semantic conventions when they have one (`http.*`, `db.*`, `gen_ai.*`),
  `museflow.*` otherwise. The image opts into their stable HTTP names (`OTEL_SEMCONV_STABILITY_OPT_IN`, in the
  `Dockerfile`): the dashboards query them.
- **Attributes from closed lists**: a route template, a status, an enum of the domain. Never a user, an artist or a
  URL: no personal data leaves in a metric ([Privacy & data](privacy-and-data.md)), and an open list would multiply
  the series.
- **Measured in the infrastructure only**: the instrumentations, the adapters and the worker. No port: the
  OpenTelemetry API already is the abstraction, and OTLP the only contract with a backend. Our instruments share one
  package, [`telemetry/metrics/`](https://github.com/ychab/museflow/tree/main/museflow/infrastructure/observability/telemetry/metrics),
  a class per theme.
- **A job counts once**, by whichever ended it: its attempt, or the sweep. A stalled job has no duration: it ends when
  the sweep finds it, long after its work stopped.
- **The LLM cost carries no payer**: the spend of each user stays in the database (`llm-usage`), the metric shows the
  trend.
- **The LLM model is the one list we don't close**: OpenRouter names the model that replied. Accepted: our settings
  bound it, as no user picks a model.
- **An LLM error is a call lost**, past its retries and its self-healing: a reply the model corrected is none.
  Not counted: a reply that is not OpenRouter's format at all, which fails its job on `unexpected`, alerted already.
- **A Spotify 429 counts each time**, retried or not: it tells that the quota is short. Our shared limit counts only
  the calls it refuses; the ones that wait for their turn are in the wait, zero for a call served at once.
- **A refusal counts in each limit that refuses**: a login checks three at once, so their sum can exceed the requests
  refused. Spotify's shared limit is not among them: `museflow.provider.rate_limited` has it.
- **The self-healing counts the first tries too**: without them, the corrections would have no rate. A call lost for
  another reason (a truncated reply, an outage) is in `museflow.llm.errors` only; an `exhausted` one is in both.
- **An email `sent` was taken by the SMTP relay**, which may still fail to deliver it. Each decoy has a purpose
  of its own: the resets asked for addresses with no account, the registrations and the email changes for addresses
  off the list.
- **An enrichment aborted** lost its enricher (credits, outage) or failed several batches in a row: the tracks enriched
  before count, as they are saved. The tracks carry no stop reason, which tells how the run ended, not what they are.

## The series budget

Each combination of attribute values is a series, and each bucket of a histogram one more: the free tier of Grafana
Cloud counts them. A user's first journey (`make e2e-up-telemetry`, then `make e2e-journey`) makes **409 series**, 72
of them for its three jobs and 64 for its LLM and Spotify calls. Projected to every route of the API and to
production's processes, about 2,000 before our own metrics. The jobs add about 200, once production's collector merges
the processes: every kind done and failed, plus one series per error code met. The LLM and the providers add about 90,
with the four models of the default settings: 64 for their tokens alone. The refusals, the self-healing, the emails and
the enrichment add 48 at most.

- The HTTP duration histograms keep fewer buckets than the conventions'
  ([`telemetry/setup.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/observability/telemetry/setup.py)).
- The request and response body sizes are dropped: half of the journey's series, for no alert or dashboard.
- Each process sends its own series, the SDK naming it (`service.instance.id`): the forked workers never overwrite
  each other's. The collector of production merges them (museflow-infra#9).

To count them, in Grafana (Explore, Prometheus), within a minute of the journey:

```promql
count({job=~"museflow.*"})
```

## What we don't measure, and why

- **Business counters** (registrations, active users, tracks imported): for five users, a curve says nothing the
  database doesn't.
- **Jobs per status**, a gauge read from the database: the queue depth and `museflow.job.wait` tell a backlog already.
- **What the sweep purges**: its log line has the counts; a stalled job shows in `museflow.job.ended`.
- **CPU, memory and garbage collection from inside the app**: Kubernetes measures every pod already.

## In development

`make up` turns telemetry on and starts `grafana/otel-lgtm`: a collector, Tempo, Prometheus and Loki behind one
Grafana, http://127.0.0.1:3001. A metric shows within a minute (`OTEL_METRIC_EXPORT_INTERVAL`).
