# Retries: backoff, retryable vs fatal

Try again what may pass, wait longer each time, and stop: never what fails the same way again.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or is refused</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "a", "name": "Client A", "color": "teal"},
    {"id": "svc", "name": "Service", "sub": "overloaded for a moment", "color": "grey"},
    {"id": "b", "name": "Client B", "color": "indigo"}
  ],
  "steps": [
    {"phase": "Retry at once"},
    {"from": "a", "to": "svc", "text": "A call: <code>503</code>", "style": "fail"},
    {"from": "b", "to": "svc", "text": "A call: <code>503</code>", "style": "fail"},
    {"from": "a", "to": "svc", "text": "Retries at once: <code>503</code>", "style": "fail"},
    {"from": "b", "to": "svc", "text": "Retries at once too: <code>503</code>", "style": "fail"},
    {"note": "svc", "style": "refused", "text": "The retries are the load: it never recovers", "detail": "Each failed call comes back, at the same time as the others"},
    {"phase": "Exponential backoff with jitter"},
    {"note": "a", "text": "Waits 0.7 s, drawn below 2 s", "detail": "Each failure doubles the bound: 2, 4, 8 s, up to a cap"},
    {"from": "a", "to": "svc", "text": "Retries: <code>200</code>"},
    {"note": "b", "text": "Waits 1.6 s, drawn below 2 s"},
    {"from": "b", "to": "svc", "text": "Retries: <code>200</code>"},
    {"note": "svc", "style": "done", "text": "The retries spread out: it recovers"},
    {"phase": "A permanent error"},
    {"from": "a", "to": "svc", "text": "A malformed request: <code>400</code>", "style": "fail"},
    {"note": "a", "style": "check", "text": "Not retried: the same request fails the same way", "detail": "It fails at once, with the reason"}
  ]
}
</script>
</div>

A remote call fails for two kinds of reasons. Some pass on their own: a dropped connection, a timeout, a service
restarting or over its rate. Others never do: a malformed request, a bad key, a bug. Retrying the second kind only
delays the failure, and pays again when the call is billed. Retrying the first kind badly makes it worse: clients that
failed together retry together, and their retries keep the service down.

## The principle

- **Retryable vs fatal** (transient vs permanent). Only an error a new try may not meet is retried: a network error, a
  timeout, a `429`, a `5xx`. A `4xx` or a domain error fails at once. The line also depends on the scope: an error
  that every following call will meet stops the whole run, not just the call.
- **Exponential backoff**: each failure doubles the wait, up to a cap, so a service that stays down is called less and
  less.
- **Jitter**: a random part of the wait, so that clients that failed at the same second don't retry at the same
  second (the **thundering herd**, or **retry storm**).
- **Caps**: on the attempts and on the total wait. A retry loop must end, so that the error reaches someone.
- **The server knows best**: a `Retry-After` header, on a `429` or a `503`, replaces the backoff.
- **One layer retries.** Retries nested at several layers multiply: three layers of 5 tries each make 125 calls to a
  service already in trouble (**retry amplification**).
- **A retry replays the request**: safe only if it is [idempotent](idempotent-writes.md), as a timeout may hide a
  success.
- **A circuit breaker** stops calling after repeated failures and fails fast, then lets one call through later to test
  the service (*half-open*).

| Strategy | The wait | The risk |
|---|---|---|
| Immediate | None | Hammers a service already down |
| Fixed delay | Always the same | Clients that failed together stay in step |
| Exponential backoff | 2, 4, 8 s…, capped | Still in step, if they failed together |
| **Exponential backoff with jitter** | Drawn below the exponential bound | A slower worst case for one client |

Marc Brooker measured the strategies in *Exponential Backoff And Jitter* (AWS Architecture Blog): with jitter, the
same work takes far fewer calls.

## In MuseFlow

```mermaid
flowchart TB
    CALL["An HTTP call<br/>(Spotify, OpenRouter)"] --> A{"The adapter:<br/>network error, 429, 5xx?"}
    A -- "yes" --> AR["Retried: backoff 2 to 60 s,<br/>or the Retry-After"] --> CALL
    A -- "no, or retries spent" --> D["A domain error"]
    REPLY["An invalid LLM reply"] --> SH["@self_heal: asked again,<br/>with the error"]
    SH -- "still invalid" --> D
    D --> U{"The use case:<br/>fatal for the run?"}
    U -- "yes" --> STOP["The run stops"]:::fail
    U -- "no, one batch<br/>(the enrichment)" --> NEXT["Batch skipped;<br/>3 in a row stop the run"]
    DB["Database or network<br/>unreachable"] --> T["The task: retried,<br/>backoff to 600 s, jitter"]
    T -- "last try" --> F["The job failed,<br/>the message dead-lettered"]:::fail
    STOP --> J["The job failed, its code;<br/>the next job resumes"]:::fail

    classDef fail stroke:#b42318,stroke-width:2px
```

Each layer retries what it alone can fix, and hands the rest up:

| Layer | Retries | Waits | Gives up |
|---|---|---|---|
| The HTTP call: tenacity `@retry` ([`http.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/http.py)) | A network error, a `429`, a `5xx` | Exponential, 2 to 60 s, no jitter; a `Retry-After` instead, if within the max wait | After 10 attempts for OpenRouter, 5 for Spotify; at once for a `Retry-After` past the max wait |
| An LLM reply: `@self_heal` | Invalid JSON, a schema violation | None: the model is shown its error | After 2 more calls |
| The enrichment use case | Nothing: a batch that fails is skipped | | After 3 failed batches in a row, or a fatal error; the taste build [pauses](checkpoints.md#the-taste-build-an-explicit-checkpoint-322) at the first |
| The Celery task (`MuseflowTask`, [`main.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/entrypoints/worker/main.py), #296) | `TRANSIENT_ERRORS`: the database or the network unreachable | Exponential, capped at 600 s, with jitter | After 5 retries: the job failed, the message to the [dead-letter queue](message-queues.md#delivery-296) |

- **A retried attempt is one warning line, without traceback**: a call that recovers never looks like a crash. Once
  Spotify's attempts are spent, the failure is an error with its traceback, unless it is a rate limit, which its
  message explains.
- **No jitter at the HTTP layer**: a handful of processes call each service, and the Spotify calls are already spaced
  by the [shared rate limiter](rate-limiting.md#the-spotify-calls-268).
- **The task retries no HTTP error**: its adapter already retried it, and turned it into a domain error. Celery
  retrying an LLM failure would hold a worker for nothing: past the adapter (credits out, a long rate limit), the job
  fails, and the next one resumes from its [checkpoint](checkpoints.md).
- **An expected failure ends the task normally** (#442): no history file, budget spent, no seed track. The job is
  `failed` with a stable code, the worker logs one warning line, and the message is acknowledged: nothing for an
  operator. Only an unexpected error, or a transient one at its last try, reaches the dead-letter queue.

### The LLM calls: each failure to its layer

The OpenRouter client ([`common/llm/client.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/common/llm/client.py))
sorts its failures by what can fix them:

| Failure | Layer | Behaviour |
|---|---|---|
| Network error, HTTP 408, 429, 5xx | `tenacity` `@retry` | The HTTP layer above; a 402 of the in-flight budget with a `Retry-After` is waited as a 429's. A wait past `OPENROUTER_HTTP_MAX_RETRY_WAIT` aborts with `LLMRateLimitError`, which the advisor and profiler turn into their domain `RateLimitExceededError`: a command never silently sleeps for hours |
| Request rejected (400, 401, 402, 503 "no provider") | `LLMRequestError` | Not retried: a bad key, missing credits or routing rules no endpoint satisfies will not fix themselves. 503 is excluded from the retries for that reason. The error carries OpenRouter's own message; a budget of the account (the key's cap, the balance, a guardrail) raises its subclass `LLMCreditsExhaustedError`, logged as an `ERROR` for the operator |
| Structurally invalid reply (bad JSON, schema violation) | `@self_heal` | Re-sends the conversation extended with the model's bad answer and the validation error, asking for corrected JSON ([Self-healing structured output](../technical/llm-pipeline.md#self-healing-structured-output)) |
| Unusable reply (no choices, provider error in a 200, refusal, truncated, empty) | `parse_completion` | Fails fast with a typed `LLMResponseError` (`no_choices`, `provider_error`, `refused`, `truncated`, `empty_response`); not retried, because showing the model its own error cannot fix them |

### Fatal for the run, or for one batch

A final failure surfaces differently by component, on purpose: the advisor and profiler translate it into a domain
exception (`DiscoveryTasteStrategyError`, `TasteProfileBuildError`) that the CLI reports or turns into a pause; the
enricher sorts its failures by scope, because it runs over a whole library and every failed batch may still be
billed:

- **Fatal for the run**: the request is refused for a reason every batch shares (400 request refused, 401 invalid key,
  402 no credits, 403 key limit, 404 unknown model, 5xx or 503 no provider, network down after the retries, rate limit
  over the cap). A 400 is fatal because `check_models` has already validated the model and its parameters: what
  remains is the request shape, such as a response schema the provider refuses, and every batch sends the same one.
  The adapter raises `EnricherUnavailableError` or `EnricherRateLimitExceededError`, and the use case stops at once.
- **Failed batch**: a rejection that may depend on the batch content (403 moderation, told from a key limit by the
  `metadata.reasons` of the error body, 413, 422), or an unusable reply. The adapter raises `TrackEnrichmentError`;
  the use case logs its message as a warning, without traceback, and moves on.
- **Circuit breaker** (#56): after `max_consecutive_failures` failed batches in a row (3, in
  `EnrichTracksConfigInput`), the use case stops anyway, naming the last failure in the reason. This caps the cost of a
  systematic failure nobody foresaw, such as a `MAX_TOKENS` too low truncating every reply, to three paid calls. A
  successful batch resets the count.

Either stop raises `TrackEnrichmentAbortedError` with the batch reached and the tracks enriched so far. Every batch
enriched before the stop is already saved, so a re-run picks up the tracks still missing a field.

## At a larger scale

- **A retry budget**: a client retries only while its retries stay under a share of its requests (10% in gRPC and
  Finagle), which caps the amplification across a fleet of clients.
- **Circuit breakers shared by every instance**, per destination, in a service mesh (Envoy's outlier detection): one
  instance learns that a service is down for all.
- **Deadline propagation**: a request carries the time it has left, and a layer drops a retry that could not end in
  time (gRPC deadlines).
- **Hedged requests**: a second copy sent once the first is slower than most, the first answer kept: a retry for
  latency, not for failures (*The Tail at Scale*, Dean and Barroso).

MuseFlow needs none of them yet: a handful of processes call each service, the task retries no error its adapter
already retried, and a job that gives up is resumed by the next one.
