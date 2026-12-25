# Splitting the API from long work

A request records the work and answers at once; a worker does the work apart, and the client follows it.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or is refused</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "client", "name": "Client", "color": "grey"},
    {"id": "api", "name": "API", "color": "teal"},
    {"id": "svc", "name": "Paid service", "sub": "slow, billed per call", "color": "amber"}
  ],
  "steps": [
    {"phase": "The work inside the request"},
    {"from": "client", "to": "api", "text": "<code>POST</code>: build my profile"},
    {"from": "api", "to": "svc", "text": "Calls, one after the other, for 20 minutes"},
    {"note": "client", "style": "refused", "text": "Gives up after a minute: the timeout of a proxy or of the client", "detail": "The work goes on, paid, for an answer no one reads"},
    {"note": "api", "style": "refused", "text": "A redeploy kills the request, and the work with it", "detail": "Meanwhile each long request holds a worker of the API"},
    {"phase": "A job"},
    {"from": "client", "to": "api", "text": "<code>POST</code>: <code>202 Accepted</code>, the job", "detail": "<code>Location: /jobs/{id}</code>, <code>Retry-After: 5</code>"},
    {"note": "api", "text": "A worker runs the job, out of any request", "detail": "A redeploy of the API leaves it alone"},
    {"from": "client", "to": "api", "text": "<code>GET /jobs/{id}</code>: <code>running</code>", "detail": "Again at the pace of <code>Retry-After</code>"},
    {"from": "client", "to": "api", "text": "<code>GET /jobs/{id}</code>: <code>done</code>, the result"},
    {"note": "client", "style": "done", "text": "Each request takes milliseconds"}
  ]
}
</script>
</div>

Some work takes minutes: an import of years of history, an LLM pass over a whole library. Run inside an HTTP request,
it outlives the timeouts of the proxies and the client, holds a worker of the API for its whole length, and dies with
any redeploy. The client gets an error, while the work may go on, or stop halfway.

## The principle

- **Asynchronous request-reply.** The request records the work and answers `202 Accepted` at once, with where to
  follow it (`Location`) and when to ask again (`Retry-After`). A worker does the work, out of any request.
- **The job record is the source of truth**: its status and its result or error live in the database, where the API
  reads them. A state machine of few states, each move a conditional write ([Compare-and-swap](compare-and-swap.md)).
- **Refuse early** what is sure to fail: an error in the request, which the user fixes at once, beats a job failed a
  minute later. The worker checks again, as the data may change once the job is queued.
- **The message carries IDs only**: the worker reloads the job, never stale data nor a secret.
- **One job of a kind at a time** when two would conflict or pay twice: a unique constraint on the active jobs
  ([Idempotent writes](idempotent-writes.md#in-museflow)).
- **Workload isolation** (the **bulkhead** pattern): the work a user waits for runs on workers apart from the
  background batches, so that a long batch never delays a short task.
- **A job must end**: a worker that dies leaves its job running. Something outside it, a sweep reading a heartbeat,
  ends it.

| How the client learns the end | The cost | Fits |
|---|---|---|
| Synchronous: the answer of the request | The request held all along | Work of a few seconds |
| **Polling** | A request every few seconds | Few clients, jobs of minutes |
| A webhook: the server calls the client back | The client needs a public address, and retries | Server to server |
| Push: SSE, WebSocket | A connection held open per client | A page showing the progress live |

## In MuseFlow

### The jobs table (#298)

```mermaid
stateDiagram-v2
    direction LR
    [*] --> pending: POST, the job row is committed
    pending --> running: a worker starts it, compare-and-swap
    running --> running: resumed, after its attempt died
    running --> done: result stored
    running --> failed: error stored, after the retries
    done --> [*]
    failed --> [*]
```

- **`POST` answers `202 Accepted`** with the job ID. The client polls `GET /jobs/{id}` until the job is `done` or
  `failed`, at the pace of the `Retry-After` both answer while the job is not ended (#329); `GET /jobs` lists the
  user's jobs.
- **One job of a kind at a time per user**: a partial unique index refuses a second one (`409 Conflict`). Two
  taste builds at once would pay the LLM twice.
- **A job sure to fail is refused before it is queued** (#428, `409`, `422` for the archive): no track to start from,
  no history file in the archive. The worker checks again: the data may change once the job is queued, and the CLI,
  which queues nothing, relies on those checks.
- **A task message carries IDs only** (`job_id`, `user_id`): the task reloads what it needs, never stale data nor a
  token.
- **No result backend, no SSE**: the table holds the status and the result or the error, Redis
  [the current step](../technical/api-and-workers.md#progress-goes-to-the-logs-and-to-the-client), and a job is short
  enough to poll. A stream to a web client waits for one (#401).

### One job, end to end

The first job, the history import (#265), sets the pattern every other one copies:

```mermaid
flowchart TB
    CLIENT["Client"] -- "1 · POST the archive" --> API["API"]
    API -- "2 · the archive, as is" --> FS[["Storage"]]
    API -- "3 · the job, pending, and NOTIFY: one commit" --> PG[("PostgreSQL<br/>museflow_job")]
    PG -- "4 · NOTIFY wakes the relay" --> RL["Relay"]
    RL -- "5 · the task message (job_id, user_id)" --> MQ["RabbitMQ"]
    MQ -- "6 · delivers it" --> WK["Worker"]
    WK -- "7 · reads it, imports, deletes it" --> FS
    WK -- "8 · running, then done or failed" --> PG
    CLIENT -. "9 · GET /jobs/{id}, polled" .-> API
```

??? example "Step by step, lane by lane (a history import)"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "client", "name": "Client", "sub": "app, curl", "color": "grey"},
        {"id": "api", "name": "API", "sub": "FastAPI", "color": "teal"},
        {"id": "fs", "name": "Storage", "sub": "shared volume or bucket", "color": "amber"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_job", "color": "indigo"},
        {"id": "relay", "name": "Relay", "sub": "publishes", "color": "green"},
        {"id": "mq", "name": "RabbitMQ", "sub": "task queue", "color": "amber"},
        {"id": "worker", "name": "Worker", "sub": "Celery task", "color": "teal"}
      ],
      "steps": [
        {"phase": "Queue, inside the request"},
        {"from": "client", "to": "api", "text": "<code>POST /api/v1/tracks/streaming-history</code>, the zip archive and the options", "detail": "Multipart, so Swagger can send it; Bearer access token"},
        {"note": "api", "style": "check", "text": "Checks without extracting: size, signature, central directory", "detail": "<a href=\"../../technical/api-and-workers/#files-go-through-the-storage-port\">Files</a>"},
        {"from": "api", "to": "fs", "text": "Stores the archive as is, under <code>history/{job_id}/</code>", "detail": "First: a job never points to a file not there yet"},
        {"from": "api", "to": "db", "text": "<code>INSERT</code> the job, <code>pending</code>, <code>published_at</code> empty; <code>pg_notify</code>; commit", "detail": "The notification leaves on commit only: a rollback sends none"},
        {"from": "db", "to": "api", "text": "A job of this kind is already pending or running", "style": "fail", "detail": "The partial unique index refuses it: the archive deleted, <code>409 Conflict</code>"},
        {"from": "api", "to": "client", "text": "<code>202 Accepted</code>, the job", "detail": "<code>Location: /api/v1/jobs/{id}</code>, <code>Retry-After: 5</code>; no call to RabbitMQ"},
        {"phase": "Publish, in the relay"},
        {"from": "db", "to": "relay", "text": "<code>NOTIFY</code> wakes the relay, which listens (<code>LISTEN</code>)", "detail": "Otherwise it wakes up every 5 seconds: a notification missed while it restarted is caught up"},
        {"from": "relay", "to": "db", "text": "Block 1: reads the jobs whose <code>published_at</code> is empty, the oldest first"},
        {"from": "relay", "to": "mq", "text": "Publishes each task <code>(job_id, user_id)</code>, confirmed by the broker", "detail": "Publisher confirms, out of any transaction. IDs only, never the archive nor a token"},
        {"from": "relay", "to": "db", "text": "Block 2: <code>published_at = now()</code> for those confirmed"},
        {"phase": "Run, in a worker"},
        {"from": "mq", "to": "worker", "text": "Delivers the message", "detail": "One at a time per process (prefetch 1), acknowledged at the end (acks late)"},
        {"from": "worker", "to": "db", "text": "Block: starts the job, <code>pending → running</code>, by a compare-and-swap", "detail": "A message for a job already running is a duplicate, dropped, unless its attempt died: <a href=\"../message-queues/#a-message-for-a-job-already-running-298\">a message for a job already running</a>"},
        {"from": "worker", "to": "fs", "text": "Reads the archive, extracts the history files one at a time on its own disk"},
        {"note": "worker", "text": "The import use case, on the files extracted, as on the CLI", "detail": "A block per chunk of tracks; a play already saved is skipped, so a second run creates none"},
        {"from": "worker", "to": "db", "text": "Block: <code>done</code>, the report as the result"},
        {"from": "worker", "to": "db", "text": "Or, after the retries: <code>failed</code>, with its error code", "style": "fail", "detail": "Transient errors only are retried, with backoff; an unexpected error then goes to the dead-letter queue"},
        {"from": "worker", "to": "fs", "text": "Deletes the archive", "detail": "Kept after a transient error, for the next try"},
        {"from": "worker", "to": "mq", "text": "Acknowledges the message"},
        {"phase": "Poll"},
        {"from": "client", "to": "api", "text": "<code>GET /api/v1/jobs/{id}</code>, every few seconds"},
        {"from": "api", "to": "db", "text": "<code>SELECT … WHERE id = … AND user_id = …</code>", "detail": "Another user's job is a 404, as an unknown one"},
        {"from": "api", "to": "client", "text": "The status, then the report or the error"}
      ]
    }
    </script>
    </div>

### Two queues, by who waits

| Queue | Tasks | Who waits |
|---|---|---|
| `museflow.batch` | History import (#265), taste profile build (#266) | No one: background work, long and paid |
| `museflow.interactive` | Playlist creation (#267), the sweep (#299) | The user, in front of the screen; the sweep, short, must not wait behind a batch |

- **Workers apart, not priorities.** A RabbitMQ priority reorders the waiting messages, never a running task: only a
  worker per queue keeps a playlist from waiting behind a taste build.
- **Routed by name**: `playlist.*` and `job.*` go to the interactive queue, the rest to the batch one. A task is
  named `<theme>.<verb>`, with its object when it is not the theme (`taste.build`, `track.history_import`).
- **Named for good**: RabbitMQ refuses to change a queue's arguments, so a change takes a new queue.

### The sweep: what no attempt is left to do (#299)

```mermaid
flowchart TB
    subgraph W["Worker, the attempt running a job"]
        S["start: running,<br/>heartbeat_at = now"] --> B["every 60 s, in its own transaction:<br/>heartbeat_at = now"]
        B -- "the job no longer running" --> C["the work cancelled:<br/>nothing more paid"]:::fail
    end
    subgraph SW["Beat, every 5 min → job.sweep (interactive queue)"]
        F["running, no heartbeat for 1 h<br/>→ failed, JobStalledError"]
        P["done or failed, ended 30 days ago<br/>→ deleted"]
        U["history/&lt;job_id&gt; untouched for 1 h,<br/>its job unknown or ended → deleted"]
        E["email links expired<br/>→ deleted"]
        F --> P --> U --> E
    end
    B -. "silent: the process died,<br/>or the database was out" .-> F

    classDef fail stroke:#b42318,stroke-width:2px
```

- **A heartbeat, not a duration**: a long build and a dead one look alike from their start time; only an attempt still
  writing tells them apart. A heartbeat the database misses is skipped, the next one may pass.
- **One hour of silence**: between two tries no one sends a heartbeat, through a retry's backoff and its wait in the queue.
  **Accepted risk**: a retry waiting longer in a busy queue is failed too; its next try finds the job failed and drops
  it, and the job the user queues again resumes from what the first one saved.
- **The heartbeat is a lease on the job**, renewed every minute: once it expired, the sweep takes the job back, and
  the heartbeat fences the work ([Leases and fencing tokens](leases-and-fencing-tokens.md)). An attempt whose job
  was failed meanwhile cancels its work at its next heartbeat, so a job the sweep gave up on is not paid for any
  longer; its end writes nothing, as for any job no longer running.
- **Celery beat is a process of its own, a single one**: two would send each round twice. A round waiting when the next is
  sent is dropped, and one that fails is the next one's to do. Beat also starts the
  [scheduled enrichment](../technical/llm-pipeline.md#scheduled-enrichment), on the batch queue, when it is on: its round queues one
  run per user, which expires the same way.
- **Every user's at once**: the sweep is the only reader across users, of the jobs and of the stored files
  (`FileStoragePort.list_prefixes`).

## At a larger scale

- **Push to the client**: SSE or a WebSocket, once a web client shows the progress live (#401), fed by the workers
  through a publish-subscribe channel.
- **Autoscaling on the queue's depth**: workers added while messages wait, removed when idle (KEDA on Kubernetes).
- **Fairness between tenants**: a cap of running jobs per user, or a queue per tenant, so that one heavy user does
  not take every worker.
- **A workflow orchestrator** for jobs of many steps across services (Temporal, Airflow), which keeps the state of
  each job itself.

MuseFlow needs none of them yet: five users at most, one job of a kind at a time each, and a poll every 5 seconds is
one indexed read.
