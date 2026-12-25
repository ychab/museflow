# Distributed tracing

One request runs through several processes: a trace ties together what each did for it, carried from one to the next
with the work.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or is refused</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "api", "name": "API", "color": "teal"},
    {"id": "mq", "name": "Broker", "color": "amber"},
    {"id": "worker", "name": "Worker", "color": "indigo"}
  ],
  "steps": [
    {"phase": "Each process logs on its own"},
    {"from": "api", "to": "mq", "text": "Queues the task, answers the client", "detail": "Its logs: request 1 of many, at 15:40:53"},
    {"from": "mq", "to": "worker", "text": "Delivers the task, a minute later"},
    {"note": "worker", "style": "refused", "text": "Fails on a remote call", "detail": "Its log names the task, not the request: which one queued it, among those of that minute?"},
    {"phase": "A trace carried with the work"},
    {"from": "api", "to": "mq", "text": "The task, with the trace context in its headers", "detail": "<code>traceparent</code>: the trace ID and the span that queued it"},
    {"from": "mq", "to": "worker", "text": "Delivers it: the worker opens its span under that context"},
    {"note": "worker", "style": "done", "text": "Its failure sits in the trace of the request, on one timeline"}
  ]
}
</script>
</div>

A request may queue work that runs later, in another process. Each process logs what it does, but its logs don't say
for which request: a failure in a worker leads back to nothing, and the time each step took is spread over several
logs on several hosts.

## The principle

- **A trace** is one request's whole path; a **span** is one step of it, with a start, a duration and attributes. A
  span names its parent: together they make a tree, drawn on a timeline.
- **Context propagation**: a process hands its trace ID and current span to the next one, in the headers of an HTTP
  call or of a message. The **W3C Trace Context** standard names the header, `traceparent`. **Baggage** carries
  key-value pairs along too.
- **Instrumentation**: libraries that wrap a web framework, a database driver or an HTTP client make the spans, with
  no code of the application; a span written by hand covers what they don't see.
- **Sampling**: tracing every request costs storage. **Head sampling** decides at the start; **tail sampling** keeps
  a trace once complete, the failed and the slow ones first.
- **A span records data**: a query, a URL, an error. What must not leave the process is stripped before it does.
- **OpenTelemetry**: one API and one wire format (OTLP), whatever the backend that stores and shows the traces
  (Jaeger, Grafana Tempo, a hosted service).

| Signal | Answers | Its cost |
|---|---|---|
| Logs | What happened, in words, at one point | Volume; joined across processes only by an ID they share |
| Metrics | How much, how often, over time | Cheap, aggregated: no single request in them |
| **Traces** | Where a request went, and where its time went | A span per step, so sampled at volume |

## In MuseFlow

A request to the API that queues a job runs in three of our processes, RabbitMQ between them: the API, the relay and
a worker. A trace follows it through all three, one span per step, so that a failed job leads back to the request
that queued it ([`telemetry/setup.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/observability/telemetry/setup.py),
[`telemetry/tracing.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/observability/telemetry/tracing.py), #269).

```mermaid
flowchart TB
    R["POST: span of the API"] --> J["museflow_job row<br/>its traceparent saved"]
    J --> P["relay: span of the publish<br/>under the job's traceparent"]
    P --> M["task message<br/>traceparent in its headers"]
    M --> W["worker: span of the task"]
    W --> C["spans of its SQL<br/>and HTTP calls"]
```

- **The outbox would break the trace.** The API never publishes: the relay, another process, reads the job from the
  database ([Transactional outbox](transactional-outbox.md)). The W3C `traceparent` of the request is saved with the
  job, and the relay publishes the task under it; Celery carries it on in the message headers.
- **Instrumented, not written.** OpenTelemetry's instrumentations of FastAPI, SQLAlchemy, httpx and Celery make the
  spans: no use case knows a trace. The CLI has none: an admin tool, run by hand, whose logs suffice.
- **The logs join the trace**: a JSON log line carries the `trace_id` and `span_id` of the span it was written in
  ([The JSON line](../technical/logging.md#the-json-line)).
- **Off by default** (`MUSEFLOW_TELEMETRY_ENABLED`, with the [metrics](../technical/observability.md)): the tests and
  a host process pay nothing. Where the spans go comes from the standard `OTEL_*` variables, which every backend
  speaks: the code never names one.
- **Nothing private leaves in a span.** The SQL is recorded without its parameters, in a
  [database error](../technical/logging.md#writing-a-log) too by default, the URLs of the API and of the
  providers without their query (a search names artists), and Redis, whose keys hold emails and addresses, is not
  traced, nor are the push notifications, whose URL is the address of a device. Accepted risk until [museflow-infra#9](https://github.com/ychab/museflow-infra/issues/9): a task failing on
  a provider call records its exception, whose chained error names the URL with its query; the collector of
  production will scrub it.
- **A trace starts at the proxy**, which drops the trace headers a client sends: a client would otherwise choose the
  trace ID of the logs, whether its request is sampled, and the baggage sent on to the providers.

In development, `make up` turns them on and its Grafana receives them: its Tempo source shows each trace on a
timeline, http://127.0.0.1:3001. A backend for production is museflow-infra#9.

## At a larger scale

- **A collector** between the processes and the backend (the OpenTelemetry Collector): it batches, scrubs and routes
  the spans, and samples by tail, keeping the failed and slow traces.
- **Exemplars**: a point of a latency metric links to a trace that made it, from a dashboard's spike to its cause.
- **Span links** for work that serves many requests at once, a batch whose span has no single parent.
- **Traces across services and teams**: the same `traceparent` through every service and API gateway, the context
  propagated by each.

MuseFlow needs none of them yet: three processes of one application, every trace kept, in one Tempo.
