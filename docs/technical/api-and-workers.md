# API and workers

Epic #271 opens MuseFlow, a single-user CLI, to a few users through an API. The long flows (enrichment, taste profile
build, playlist creation, history import) run as background jobs on Celery workers. It is a learning showcase: a
production-like stack rather than the leanest one.

This page holds the decisions every sub-issue relies on; each section names the issue that builds it.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or is refused</span>
</div>

## At a glance

```mermaid
flowchart LR
    CLIENT["Client<br/>(app, curl)"]
    subgraph RUN["Docker compose"]
        direction LR
        PX["proxy<br/>nginx, caps the bodies"]
        API["api<br/>FastAPI"]
        MQ["RabbitMQ<br/>broker"]
        RL["relay<br/>publishes the jobs"]
        BT["Celery beat<br/>sends the sweep"]
        WK["workers<br/>Celery, prefork<br/>batch, interactive"]
        PG[("PostgreSQL<br/>jobs table")]
        RD[("Redis<br/>rate limits, locks")]
        VOL[["named volume<br/>uploaded files"]]
    end
    EXT["Spotify<br/>OpenRouter"]

    CLIENT -- "POST: 202 + job ID<br/>GET /jobs/{id}: poll" --> PX
    PX -- "forwards" --> API
    API -- "job row + NOTIFY" --> PG
    PG -- "LISTEN, unpublished jobs" --> RL
    RL -- "task: job_id, user_id" --> MQ
    MQ -- "delivers" --> WK
    BT -- "job.sweep, every 5 min" --> MQ
    WK -- "status, result" --> PG
    API -- "rate limits" --> RD
    WK -- "Spotify limiter" --> RD
    API -- "writes" --> VOL
    WK -- "reads" --> VOL
    WK --> EXT
```

| Concern | Choice | Rejected, and why |
|---|---|---|
| Task queue | Celery | A custom queue: retries, acknowledgements and dead letters to rewrite. Lighter ones (arq, Dramatiq): Celery is the one most codebases use |
| Broker | RabbitMQ | Redis: a dead worker's task comes back only after a visibility timeout, where RabbitMQ redelivers it at once |
| Shared state | Redis: one rate limiter (#346), for the authentication routes (#264) and Spotify (#268) | PostgreSQL: a counter written on every request belongs in memory |
| Job state | A `jobs` table (#261) | A Celery result backend: keyed by task, expiring, unaware of users |
| Publishing a job | A relay reads the `jobs` table (#261) | The API publishing after its commit: a crash in between loses the message |
| Files | A storage port on a named volume (#249) | A cloud bucket: a cost for now, one more adapter later |
| Task queues | Two, by who waits: batch and interactive | One queue: a playlist would wait behind an enrichment |
| In front of the API | An nginx reverse proxy (#304): the only service a client reaches, capping the request bodies | Uvicorn facing the clients: it receives a body whole before any check |
| Services | One application, three entrypoints | Microservices: out of scope, see [lessons learned](../product/lessons-learned.md#if-it-grew-services-not-one-app) |

## The jobs table is the source of truth

A long flow can't run inside an HTTP request: the API records the job, answers at once, and the client polls it.

- **`POST` answers `202 Accepted`** with the job ID. The client polls `GET /jobs/{id}` until the job is `done` or
  `failed`, at the pace of the `Retry-After` both answer while the job is not ended (#329); `GET /jobs` lists the
  user's jobs.
- **One job of a kind at a time per user**: a partial unique index refuses a second one (`409 Conflict`). Two
  enrichments at once would pay the LLM twice.
- **A task message carries IDs only** (`job_id`, `user_id`): the task reloads what it needs, never stale data nor a
  token.
- **No result backend, no SSE, no percentage**: the table holds the status and the result or the error, and a job is
  short enough to poll. A stream to a web client waits for one (#401).
- **Typed per kind**: `GET /jobs/{id}` documents the input and the result of each kind of job, the error as the name
  of its exception (#265).

```mermaid
stateDiagram-v2
    direction LR
    [*] --> pending: POST, the job row is committed
    pending --> running: a worker starts it, compare-and-set
    running --> running: resumed, after its attempt died
    running --> done: result stored
    running --> failed: error stored, after the retries
    done --> [*]
    failed --> [*]
```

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
    WK -- "7 · extracts, imports, deletes the files" --> FS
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
        {"id": "fs", "name": "Storage", "sub": "shared volume", "color": "amber"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_job", "color": "indigo"},
        {"id": "relay", "name": "Relay", "sub": "publishes", "color": "green"},
        {"id": "mq", "name": "RabbitMQ", "sub": "task queue", "color": "amber"},
        {"id": "worker", "name": "Worker", "sub": "Celery task", "color": "teal"}
      ],
      "steps": [
        {"phase": "Queue, inside the request"},
        {"from": "client", "to": "api", "text": "<code>POST /api/v1/tracks/streaming-history</code>, the zip archive and the options", "detail": "Multipart, so Swagger can send it; Bearer access token"},
        {"note": "api", "style": "check", "text": "Checks without extracting: size, signature, central directory", "detail": "<a href=\"#files-go-through-the-storage-port\">Below</a>"},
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
        {"from": "worker", "to": "db", "text": "Block: starts the job, <code>pending → running</code>, by a compare-and-set", "detail": "A message for a job already running is a duplicate, dropped, unless its attempt died: <a href=\"#a-message-for-a-job-already-running\">below</a>"},
        {"from": "worker", "to": "fs", "text": "Reads the archive, extracts the history files one at a time, stores each"},
        {"note": "worker", "text": "The import use case, on the files extracted, as on the CLI", "detail": "A block per chunk of tracks; a play already saved is skipped, so a second run creates none"},
        {"from": "worker", "to": "db", "text": "Block: <code>done</code>, the report as the result"},
        {"from": "worker", "to": "db", "text": "Or, after the retries: <code>failed</code>, with the name of the error", "style": "fail", "detail": "Transient errors only are retried, with backoff; then the dead-letter queue"},
        {"from": "worker", "to": "fs", "text": "Deletes the archive and the files extracted", "detail": "Kept after a transient error, for the next try"},
        {"from": "worker", "to": "mq", "text": "Acknowledges the message"},
        {"phase": "Poll"},
        {"from": "client", "to": "api", "text": "<code>GET /api/v1/jobs/{id}</code>, every few seconds"},
        {"from": "api", "to": "db", "text": "<code>SELECT … WHERE id = … AND user_id = …</code>", "detail": "Another user's job is a 404, as an unknown one"},
        {"from": "api", "to": "client", "text": "The status, then the report or the error"}
      ]
    }
    </script>
    </div>

### Delivery and retries

- **At least once.** A message is acknowledged once its task is over (`acks_late`): a worker that dies leaves it to
  another. A task may then run twice, so **every task is idempotent**: it starts its job by a compare-and-set, and the
  use cases resume from their checkpoints.
- **Transient errors only are retried** (database or network unreachable), 5 times with backoff. A domain error would
  fail the same way again.
- **Failed messages go to a dead-letter queue**, `museflow.dead_letter`, read with `make broker-dead-letters`.
- **A consumer timeout per queue** catches a worker that hangs: 2 hours for the batch queue (a first enrichment takes
  8 minutes), 15 minutes for the interactive one.

### Two queues, by who waits

| Queue | Tasks | Who waits |
|---|---|---|
| `museflow.batch` | History import (#265), enrichment (#262), taste profile build (#266) | No one: background work, long and paid |
| `museflow.interactive` | Playlist creation (#267) | The user, in front of the screen |

- **Workers apart, not priorities.** A RabbitMQ priority reorders the waiting messages, never a running task: only a
  worker per queue keeps a playlist from waiting behind an enrichment.
- **Routed by name**: `playlist.*` goes to the interactive queue, the rest to the batch one. A task is named
  `<theme>.<object>_<verb>` (`track.history_import`).
- **Named for good**: RabbitMQ refuses to change a queue's arguments, so a change takes a new queue.

### The relay: the jobs table is the outbox

Committing the job and publishing its message are two writes to two systems, with no transaction across them. If the
API published after its commit, a crash in between would leave the job `pending` with no message, for good.

So the API only commits the job, with an empty `published_at` and a `pg_notify`. A **relay**, a process of its own,
publishes the jobs whose `published_at` is empty, then sets it: the pattern is called a *transactional outbox*.

- **Woken by `LISTEN/NOTIFY`**, sent on commit only. A 5-second poll catches a notification missed.
- **Publishes out of any transaction**, each message confirmed by RabbitMQ. A failed publish waits for the next round.
- **Under the trace of the request**, saved with the job: the outbox would break it otherwise
  ([Traces](logging.md#traces)).
- **A single relay** (the `relay` service, `make run-relay`). Several would need a lease (the pattern of #246); at a
  much larger scale, change data capture (Debezium).

```mermaid
flowchart TB
    START(["LISTEN museflow_job"]) --> CLEAR["Lowers the wake flag"]
    CLEAR --> ROUND["Publishes up to 100 jobs"]
    ROUND --> FULL{"100?"}
    FULL -- "yes, more wait" --> CLEAR
    FULL -- "no" --> WAIT{"Waits"}
    WAIT -- "NOTIFY, or 5 s" --> CHECK["Reconnects if not listening"]
    CHECK --> CLEAR
    WAIT -- "SIGTERM" --> STOP(["Stops"])
```

??? example "When the relay fails mid-round"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "api", "name": "API", "sub": "FastAPI", "color": "teal"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_job", "color": "indigo"},
        {"id": "relay", "name": "Relay", "sub": "publishes", "color": "green"},
        {"id": "mq", "name": "RabbitMQ", "sub": "broker", "color": "amber"},
        {"id": "worker", "name": "Worker", "sub": "Celery task", "color": "teal"}
      ],
      "steps": [
        {"phase": "1. The API dies right after its commit"},
        {"from": "api", "to": "db", "text": "Commits the job"},
        {"note": "api", "text": "Crashes", "style": "refused", "detail": "Publishing from the API, the message would never leave: the job pending for good, its kind blocked"},
        {"from": "relay", "to": "mq", "text": "The job is in the table: the relay publishes it all the same"},
        {"note": "worker", "text": "The job runs", "style": "done"},
        {"phase": "2. RabbitMQ is down"},
        {"from": "relay", "to": "mq", "text": "The publish fails", "style": "fail"},
        {"note": "relay", "text": "<code>published_at</code> stays empty: tried again on the next round, until the broker is back", "detail": "The API still accepts jobs: they wait, <code>pending</code>"},
        {"phase": "3. The relay dies between the publish and block 2"},
        {"from": "relay", "to": "mq", "text": "Message published and confirmed"},
        {"note": "relay", "text": "Crashes before <code>published_at</code>", "style": "refused"},
        {"from": "relay", "to": "mq", "text": "Restarted, it publishes again: the job has two messages", "detail": "At least once"},
        {"from": "worker", "to": "db", "text": "Message 1 starts the job; message 2 finds it running, and is dropped", "detail": "Next section"}
      ]
    }
    </script>
    </div>

### A message for a job already running

A worker starts its job by a compare-and-set, `UPDATE … SET status = 'running' WHERE status = 'pending'`: of two
workers, only one wins. But a `running` job may be alive, or left by a worker that died. The message tells:

| Job | Message | The worker |
|---|---|---|
| `pending` | any | starts it |
| `running` | fresh | drops it: a duplicate of the relay's (case a) |
| `running` | redelivered, or a retry | resumes it: its attempt died (cases b, c) |
| `done`, `failed` | any | drops it: over |

??? example "Case a: a duplicate of the relay"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "relay", "name": "Relay", "sub": "publishes", "color": "green"},
        {"id": "mq", "name": "RabbitMQ", "sub": "broker", "color": "amber"},
        {"id": "a", "name": "Worker A", "sub": "container 1", "color": "teal"},
        {"id": "b", "name": "Worker B", "sub": "container 2", "color": "indigo"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_job", "color": "grey"}
      ],
      "steps": [
        {"phase": "The relay publishes twice (case 3 above)"},
        {"from": "relay", "to": "mq", "text": "Message 1, then message 2 after its restart"},
        {"phase": "Message 1 starts the job"},
        {"from": "mq", "to": "a", "text": "Delivers message 1"},
        {"from": "a", "to": "db", "text": "Starts the job: <code>pending → running</code>, one row updated", "detail": "Two workers starting it at once queue on the row lock; the second one checks the status again on the committed row"},
        {"phase": "Message 2 comes meanwhile"},
        {"from": "mq", "to": "b", "text": "Delivers message 2", "detail": "A fresh message: <code>redelivered = false</code>, <code>retries = 0</code>"},
        {"from": "b", "to": "db", "text": "Starts the job: no row updated, the job is running", "style": "fail"},
        {"note": "b", "text": "Running + a fresh message: a duplicate, someone works on it. Acknowledged and dropped", "style": "refused"},
        {"from": "a", "to": "db", "text": "<code>done</code>, with the result"},
        {"note": "db", "text": "The job ran once, the LLM was paid once", "style": "done"}
      ]
    }
    </script>
    </div>

??? example "Case b: the whole worker dies"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "mq", "name": "RabbitMQ", "sub": "broker", "color": "amber"},
        {"id": "a", "name": "Worker A", "sub": "container 1", "color": "teal"},
        {"id": "b", "name": "Worker B", "sub": "container 2", "color": "indigo"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_job", "color": "grey"}
      ],
      "steps": [
        {"from": "mq", "to": "a", "text": "Delivers the message"},
        {"from": "a", "to": "db", "text": "Starts the job, then commits batches 1 to 3, each in its own block"},
        {"note": "a", "text": "Container killed mid-batch 4 (a redeploy): nothing acknowledged", "style": "refused"},
        {"note": "mq", "text": "The connection of A drops: the unacknowledged message goes back to the queue"},
        {"from": "mq", "to": "b", "text": "Delivers the same message again", "detail": "<code>redelivered = true</code>"},
        {"from": "b", "to": "db", "text": "Starts the job again: running + redelivered, its worker died", "style": "", "detail": "No one works on it any more"},
        {"from": "b", "to": "db", "text": "Skips batches 1 to 3, already committed, runs the rest, then <code>done</code>"},
        {"note": "db", "text": "Dropping the message instead would leave the job running for good, its kind blocked by the unique index", "style": "done"}
      ]
    }
    </script>
    </div>

??? example "Case c: only the task's process dies"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "mq", "name": "RabbitMQ", "sub": "broker", "color": "amber"},
        {"id": "main", "name": "Worker A", "sub": "main process", "color": "teal"},
        {"id": "c1", "name": "Child 1", "sub": "runs the task", "color": "indigo"},
        {"id": "c2", "name": "Child 2", "sub": "forked instead", "color": "green"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_job", "color": "grey"}
      ],
      "steps": [
        {"from": "mq", "to": "main", "text": "Delivers the message"},
        {"from": "main", "to": "c1", "text": "Hands the task to child 1"},
        {"from": "c1", "to": "db", "text": "Starts the job, commits batches 1 and 2"},
        {"note": "c1", "text": "Killed by the kernel, out of memory: the main process survives", "style": "refused"},
        {"note": "main", "text": "Sees the child lost (<code>WorkerLostError</code>), forks child 2"},
        {"from": "main", "to": "mq", "text": "Publishes a retry of the task, acknowledges the original", "detail": "<code>task_retry_on_worker_lost</code>: a new message, <code>retries = 1</code>"},
        {"from": "mq", "to": "main", "text": "Delivers the retry, to child 2"},
        {"from": "c2", "to": "db", "text": "Starts the job again: running + a retry, its attempt died; resumes at batch 3"},
        {"note": "db", "text": "Not redelivered (a new message), but <code>retries</code> tells", "style": "done"}
      ]
    }
    </script>
    </div>

### What catches each failure

```mermaid
flowchart LR
    F1["A NOTIFY lost<br/>(relay restarting)"]:::fail --> M1["The 5-second poll"]:::ok
    F2["RabbitMQ down<br/>when the relay publishes"]:::fail --> M2["published_at stays empty:<br/>published on the next round"]:::ok
    F3["The relay dies after a publish,<br/>before marking it"]:::fail --> M3["Published again:<br/>the worker drops the duplicate"]:::ok
    F4["A worker dies<br/>(crash, redeploy)"]:::fail --> M4["Message never acknowledged:<br/>redelivered, the job resumed"]:::ok
    F5["The task's process dies<br/>(out of memory)"]:::fail --> M5["Retried by the worker:<br/>the job resumed"]:::ok
    F6["A transient error<br/>(database, network)"]:::fail --> M6["Retried with backoff;<br/>failed at the last try"]:::ok
    F7["Dies on every try, or its last try<br/>can't reach the database"]:::fail --> M7["Its heartbeat stops:<br/>the sweep fails it"]:::ok

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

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
        F --> P --> U
    end
    B -. "silent: the process died,<br/>or the database was out" .-> F

    classDef fail stroke:#b42318,stroke-width:2px
```

- **A heartbeat, not a duration**: a long enrichment and a dead one look alike from their start time; only an attempt
  still writing tells them apart. A heartbeat the database misses is skipped, the next one may pass.
- **One hour of silence**: between two tries no one sends a heartbeat, through a retry's backoff and its wait in the queue.
  **Accepted risk**: a retry waiting longer in a busy queue is failed too; its next try finds the job failed and drops
  it, and the job the user queues again resumes from what the first one saved.
- **The heartbeat fences the work**: an attempt whose job was failed meanwhile cancels its work at its next heartbeat, so a
  job the sweep gave up on is not paid for any longer; its end writes nothing, as for any job no longer running.
- **Celery beat is a process of its own, a single one**: two would send each round twice. A round waiting when the next is
  sent is dropped, and one that fails is the next one's to do.
- **Every user's at once**: the sweep is the only reader across users, of the jobs and of the stored files
  (`FileStoragePort.list_prefixes`).

## The worker is a third entrypoint

Like the CLI and the API, the worker parses its input (the task message), builds its adapters from the `Wiring` and
calls a use case (#260). A task holds no logic.

```mermaid
flowchart TB
    subgraph MAIN["celery worker (main process): no database, no event loop"]
        direction LR
        C1["child 1<br/>asyncio.Runner<br/>Wiring.open(): engine + pool"]
        C2["child 2<br/>asyncio.Runner<br/>Wiring.open(): engine + pool"]
        CN["child N<br/>…"]
    end
    MQ["RabbitMQ"] --> C1 & C2 & CN
    C1 & C2 & CN --> PG[("PostgreSQL")]
```

- **Prefork, sync tasks.** Each child process keeps one event loop for its life; a task runs its coroutine on it.
- **The engine is created in the child**, never at import: a pool of connections can't cross a `fork`.
- **The connection budget.** Each child holds a pool of 3 connections: 12 for the workers of Docker Compose, next to
  the API's 15 and the relay's 2, within PostgreSQL's 100.
- **The same use cases as the CLI**, with the same rule: no transaction open during an LLM or Spotify call
  ([Unit of work](unit-of-work.md)).

## Progress goes to the logs

The worker writes the progress events of the use cases to the logs, at `INFO`, counts only
([Logging & output](logging.md)): an operator follows a job with `docker compose logs`. The client sees the status;
tracing a request across the API, the broker and the worker comes with #269.

## Files go through the storage port

An upload can't travel in a task message: the API stores it through `FileStoragePort` (#249), on a volume the workers
share, and the job's input says where. The streaming history export (#265) is a zip archive, untrusted input:

```mermaid
flowchart TB
    UP["The upload"] --> API{"API: size,<br/>signature, directory"}
    API -- "refused" --> R1["415, 413:<br/>nothing stored"]:::fail
    API -- "looks right" --> ZIP[["history/{job_id}/archive.zip<br/>as is"]]
    ZIP --> WK{"Worker: extracts,<br/>counting the bytes"}
    WK -- "over a cap" --> R2["Job failed:<br/>ArchiveTooLargeError"]:::fail
    WK -- "history files only" --> FILES[["history/{job_id}/files/{rank}/{name}"]]
    FILES --> IMP["The import use case"]
    IMP --> DEL["Job ended:<br/>history/{job_id}/ deleted"]

    classDef fail stroke:#b42318,stroke-width:2px
```

- **The API checks what it can without extracting**, then stores the archive as is. The name and the media type,
  chosen by the client, prove nothing and are not checked; the zip signature and a readable central directory turn a
  wrong file away before it is stored, in the use case that queues the job. The cap,
  100 MB, leaves room: an export of a decade weighs about 12. The entries are counted before the directory is read,
  off the event loop: a directory of millions of empty entries would hold the API for seconds.
- **The worker extracts it, one file at a time,** through the `extract_history_archive` use case, which
  `tracks history --archive` runs as well, within the same caps. The caps count the bytes really decompressed, never the sizes the
  archive declares, which a zip bomb fakes: 100 MB a file (the import reads each whole), 1 GB in all, 1,000 entries.
- **An entry's path is never used**, only its file name: `../../` leads nowhere. Each file goes in a folder of its
  rank in the archive, so two files of the same name, from two folders, are both kept: the import skips the plays
  saved twice.
- **The files are deleted when the job ends**, done or failed for good. A transient error keeps them for the next try,
  which extracts them again under the same keys.

| A bad upload | Caught by | The client sees |
|---|---|---|
| Not a zip, unreadable | API | `415` |
| A body over 100 MB | Proxy, before reading it | `413` |
| Over 1,000 entries | API | `413` |
| An import already pending or running | The unique index | `409`; the archive is deleted |
| A zip bomb | Worker | The job `failed`, `ArchiveTooLargeError` |
| A path climbing out (`../`, absolute) | Worker | Nothing: the file is kept under its name |
| No streaming history file in it | Worker | The job `failed`, `StreamingHistoryFilesNotFoundError` |

**Left behind, then swept.** The API dying between storing the archive and committing its job leaves the archive
behind, and a job failed after its last try keeps its files: [the sweep](#the-sweep-what-no-attempt-is-left-to-do-299)
deletes both, an hour after their last write. **Accepted risk**: a CLI import (no job) running longer than an hour
loses its files.

**The proxy** (`conf/docker/nginx/default.conf.template`) is the only service of the stack with a published port. A body
over 1 MB is refused (`413`, a problem details body as the API's), over the archive cap on the upload route: from its
`Content-Length` before reading it, or as soon as it crosses the cap without one. It sets read timeouts against slow
clients, and receives a body whole before passing it on, so that a slow upload holds no API worker. The API trusts it
with the size of a body, and reads an upload whole: it is never reached without the proxy. The archive cap is
`MUSEFLOW_HISTORY_UPLOAD_ARCHIVE_MAX_SIZE_MB` in `docker-compose.yml`.
It looks up the app's address through Docker's DNS again every few seconds: a recreated app container gets a new
address, which a proxy resolving it once at startup would keep calling, answering `502` until it restarts.

## A paid job resumes from its data

The enrichment (#262) is the first job that pays an LLM: `POST /tracks/enrichment` queues it, with the fields to fill
(genres, moods, sung languages, all by default). It runs the use case of `museflow enrich tracks`, batch by batch,
each batch saved in a transaction of its own. A try that dies leaves those batches saved.

**The data is the checkpoint.** A track enriched has its fields, a track left has none: a try that resumes asks for
the tracks still missing a field, and pays only for them. Nothing records how far a try went.

```mermaid
flowchart LR
    T1["Try 1<br/>batches 1 to 3 saved"] --> K["Killed<br/>mid-batch 4"]:::fail
    K --> T2["Try 2, resumed<br/>the tracks still missing a field"]
    T2 --> B["Batch 4 and the rest:<br/>paid once"]:::ok
    T2 -. "batches 1 to 3:<br/>no longer missing" .-> S["Not sent again"]:::ok

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

- **No `force`, no `limit`** through the API: both would break the resume. With `force`, a try that resumes can't
  tell the tracks done again from the others and pays the whole library once more; with `limit`, it counts its cap
  from the tracks left and goes past it.
- **A `reset` redoes the enrichment** (#313): the fields asked for are cleared on every track of the user when the job
  is queued, in the transaction of its insert. A job already active fails the insert (`409`) and the tags stay as they
  were; once queued, the job resumes from the tracks still empty, like any other, and the reset is paid once. Until
  the job is done the tracks have no tags, and a taste build run meanwhile sees them empty; the old tags are lost,
  short of `museflow enrich export` before. **Accepted risk**: a job stopped by the
  [budget](#a-paid-job-is-capped-by-the-users-budget) leaves the tracks it did not reach empty until a job after the
  period; the route asks to queue a reset with budget ahead.
- **Neither the model nor the batch size**: they set the cost, the owner's call, in the settings.
- **A job with nothing to enrich** is done at once, with nothing enriched: queuing reads no track.

| What fails | What happens | Paid again |
|---|---|---|
| OpenRouter answers `5xx`, or times out | The adapter retries the call | Nothing: a failed call is not billed |
| An invalid reply | Asked again (`@self_heal`), then the batch fails; 3 in a row stop the job | The replies asked again |
| OpenRouter down, a rate limit longer than the client waits | The job fails (`TrackEnrichmentAbortedError`): queue another one, it resumes | Nothing |
| The OpenRouter key's credits spent (its cap, the balance, a guardrail budget) | The job fails alike, and an `ERROR` log tells the operator to top the key up: every user's paid jobs fail until then | Nothing |
| The database, while a batch is saved | A transient error: the task is retried, and resumes | That one batch: accepted risk |
| The worker or its process, killed | Redelivered or retried: the job resumes | The batch in flight |
| The configured model, gone from OpenRouter or missing a parameter | The job fails (`LLMModelError`) before any batch. Queuing another one fails alike: the operator fixes the setting | Nothing |
| The user's [budget](#a-paid-job-is-capped-by-the-users-budget), spent before a batch | The job fails (`LLMBudgetExceededError`), no automatic retry: a job queued after the period resumes | Nothing |

**The cost stays with the owner.** The job's result counts the tracks enriched and the batches failed, never an
amount: the worker logs the cost of each try, and records it in `museflow_llm_usage`, read with
`museflow llm usage`. A process killed loses at most the batch in flight: the usage is saved with each batch (#312),
and the [budget](#a-paid-job-is-capped-by-the-users-budget) sums it.

### A taste profile build resumes from its checkpoint

The build (#266) is the second paid job: `POST /taste-profiles` queues it, with the title, the name (the title as a
slug by default) and whether to seed it with rated tracks only. Unlike the enrichment, a build already has a
checkpoint, saved with each listening period, and a lease that keeps two builds off one profile (#243). The state of
the profile tells what the request does:

```mermaid
flowchart TB
    P["POST /taste-profiles"] --> F{"The profile"}
    F -- "none" --> N["202: built from scratch"]:::ok
    F -- "building<br/>(paused, its job failed)" --> R["202: resumed from its checkpoint"]:::ok
    F -- "building,<br/>another rated_only" --> C0["409: send the same,<br/>or delete it"]:::fail
    F -- "finished" --> C1["409: delete it first"]:::fail
    F -- "held by a CLI build" --> C2["409: a build is running"]:::fail
    F -- "a build job active,<br/>any profile" --> C3["409: the jobs index"]:::fail

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

- **The worker always resumes**: a try picks up after the last period saved, whether a pause, a dead worker or a
  transient error stopped the one before. A paused build (a rate limit, an invalid reply) fails its job with
  `TasteProfileBuildPausedError`: the same request queues the job that resumes it.
- **A resume reads its first cut back.** The first checkpoint saves the periods the build cut, with their tracks as
  they were: a resume reads them back instead of cutting the history again, which an import, a rating or a delete
  since would cut otherwise, mixing two cuts in one profile. What changed is left for the next build. The cut holds one
  `rated_only`: a request asking for the other is refused, at the POST and again by the build.
- **The lease knows its job.** A dead try leaves its lease until it expires; the message is redelivered at once. A claim
  from the same job takes that lease over, with a new fencing token: the mirror of the `running` rule above, as a job
  runs one try at a time. Any other build waits for the lease to expire, and a try that was not dead stops at its next
  checkpoint.
- **A finished profile is never built again by a resume**: a try killed after saving it, before its job was done,
  finds it finished and returns it, paying nothing.
- **Only the title, the name and `rated_only`** through the API: the seed cap, the batch size and the models set the
  cost, the owner's call, in the settings.

| What fails | What happens | Paid again |
|---|---|---|
| A rate limit, an invalid reply after `@self_heal` | The job fails (`TasteProfileBuildPausedError`): the same request resumes it | Nothing |
| The user's [budget](#a-paid-job-is-capped-by-the-users-budget), spent before a period or the reflection | The job fails (`LLMBudgetExceededError`): the same request resumes it, once the period is over | Nothing |
| The database, while a period is saved | A transient error: the task is retried, takes its lease back, resumes | That one period: accepted risk |
| The worker or its process, killed | Redelivered or retried: the job takes its lease back, resumes | The period in flight, or the reflection |
| Killed after the profile was saved | The next try returns the profile: the job is done | Nothing |
| A try still alive after its job moved on | Its next checkpoint finds the lease taken over: it stops | One period at most |

### A playlist starts over, once saved it is found again

Creating a playlist (#267) is the first job that writes outside our database: `POST /playlists/discovery`,
`/playlists/exploration` and `/playlists/history` each queue one, on the interactive queue. The client polls the job,
then reads the playlist by the `playlist_id` of its result.

```mermaid
flowchart TB
    S["A try starts"] --> F{"A playlist saved<br/>with this job?"}
    F -- "yes" --> D["Done with it: nothing called"]:::ok
    F -- "no" --> A["The advisor attempts<br/>(discovery, exploration)"]
    A --> P["Created on the provider"]
    P --> B["Saved with its job_id"]
    B --> D2["Done"]:::ok
    A -. "killed" .-> R["Next try: starts over"]
    P -. "killed before the save" .-> O["An orphan on the provider,<br/>a second playlist: accepted risk"]:::fail

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

- **No resume halfway**: the advisor answers otherwise each time, so a second try starts over and pays the advisor
  again, a few calls. Each attempt saves its cost as it ends (#318).
- **The playlist knows its job** (`job_id`, unique): a try killed after the save, before its job was done, finds the
  playlist and returns it.
- **Accepted risk: a duplicate.** A try killed between the creation on the provider and its save leaves a playlist
  there that nothing records, and the next try creates another. Spotify takes no idempotency key: finding the first
  again would take an intent saved before the call, then a search of the user's playlists to settle it, a cost out
  of proportion to a playlist the user deletes.
- **Checked at the POST**: the provider connected, and for a discovery the taste profile found and finished (`409`,
  `404`). The job keeps the name of the profile checked, so a profile built before it runs does not take its place.
- **The user's choices only** (prompt, focus, profile, title, target size; the filters of the history): the tuning
  comes from the settings, as for the CLI. No dry run: its outcome is a list of tracks, not a playlist.

**Read and deleted without a job (#254).** `GET /playlists/{playlist_id}` answers it with its tracks, in its order.
`DELETE /playlists/{playlist_id}` removes it from the provider's library first, inside the request: one short call,
not worth a job and its polling. A user deleting a playlist expects it gone everywhere; `include_remote=false` keeps
it on the provider, the way out when the provider is disconnected. The provider failing leaves it here (`502`, `503`
when rate limiting).

- **Accepted risk: kept here, gone from the provider.** A request dying between the removal on the provider and the
  delete here keeps the row. The client got an error and sends the request again: the provider ignores a playlist
  no longer in the library, and the row goes. No sweeper: checking each playlist on the provider costs a call per
  row, for what a retry settles.

## The rating loop belongs to the client

The CLI rates in one interactive loop: it lists the tracks, then asks for a score, a skip or a blacklist, one track at
a time. Over HTTP the client drives that loop (#257), and each answer is its own request, saved at once. A rating is
a value of its track, not a resource of its own: its routes live under `/tracks`, grouped in a "track ratings" section
of the OpenAPI docs.

```
GET    /tracks/unrated?source=history|discovery&artist=&limit=   the next tracks to rate
PUT    /tracks/{track_id}/rating        {"score": 8}             rate it, or rate it again
PUT    /tracks/{track_id}/rating/skip                            never ask for its rating again
DELETE /tracks/ratings?source=history                            clear the ratings of a source
```

- **The unrated tracks**: the history ones the most played first, without those whose rating was skipped for good,
  and can be narrowed to one `artist`; the discovery ones the newest first. Each track carries its provider links,
  so that the client opens it there: playback on a device stays CLI-only.
- **Rating and skipping are idempotent** (`204`); another user's track is a `404`. Clearing the ratings of a source,
  as the CLI `--reset`, makes its tracks unrated again.
- **A playlist** is rated from `GET /playlists/{playlist_id}`, whose tracks carry their score: no list repeats it.
  The blacklist after a low score goes through the blacklist routes below: the client already holds the track's
  name and primary artist.

## Cleaning the library: search, then delete (#259)

The CLI `tracks delete` finds tracks by filters, lists them, then deletes them once confirmed: a podcast or a lullaby
in the imported history. Over HTTP the client runs the same two steps, and the user picks the tracks in between.

```
GET  /tracks?provider=spotify&artist=&name=&source=&cursor=&limit=   a page of the tracks found, sorted by name
POST /tracks/batch-delete   {"provider": "spotify", "track_ids": […]}  delete the tracks picked
```

- **A part, ignoring case**: `artist` searches the primary artist, `name` the track's name, both with `ILIKE`; a `%`
  or a `_` typed is a character, not a wildcard. The CLI matches the same way, and always lists what it found before
  asking.
- **The provider is required**, though Spotify is the only one: a delete unlinks it, and deletes the tracks left with
  no provider. The client sends it from a select of one option, and a second provider changes no route.
- **A `POST`, not a `DELETE`**: HTTP gives no meaning to a body on a `DELETE`, which some proxies drop, and the IDs
  in the query outgrow the URL length servers accept (8 KB for nginx: about 170 UUIDs). Google's API guidelines name
  the same answer `:batchDelete` (AIP-235). One request takes up to 500 IDs; another user's are ignored, and
  `deleted_count` leaves them out.

## The stats are rankings, not pages (#256)

The CLI `stats` commands, over HTTP: the user's library ranked, read from the database alone.

```
GET /stats/artists            ?source=&score_min=&score_max=&confidence=&sort=&limit=   the artists, ranked
GET /stats/tags               ?field=genre|mood|locale&tier=&…                          the tags, ranked
GET /stats/tracks             ?score_min=&score_max=&sort=score|played_count&limit=     the rated tracks
GET /stats/artist-candidates  ?source=&max_tracks=&min_avg=&limit=                      artists to explore
```

- **A `limit`, no page**: a ranking is computed whole, then cut; a second page would compute it all again to drop
  half of it. Up to 200 rows: a client wanting more than a screen asks for them once, and pages itself.
- **An object, never a bare list**: `{"items": […]}`, with `unenriched_count` beside the tags. A field added later
  breaks no client.
- **The top tracks are sorted in SQL**: by rating or plays, then by primary artist, cut by the `LIMIT`. The CLI read
  every rated track to sort them in Python.
- **The `confidence` defaults to the server's setting**: the contract publishes no number a deployment would change.
- **Contradicting parameters are refused** (`422`): a lowest rating above the highest, a genre `tier` on another field.
  An empty ranking would read as a library without such tracks.
- **Accepted risk, no rate limit**: a ranking aggregates all of the user's tracks, so a user flooding these routes
  loads the shared database. A per-user limit, as on the login, would close it.

## The blacklist is two paged collections

The artists and tracks a user never wants suggested (#253). The two kinds of entries have their own collection, each
paged as any other: a blacklist stays short in practice, but nothing caps it, and a page bounds what one request reads.

```
GET    /blacklist/artists                                  paged, the newest first
GET    /blacklist/tracks                                   paged, the newest first
POST   /blacklist/artists  {"artist_name": "…"}            201, the entry
POST   /blacklist/tracks   {"name": "…", "artist_name": "…"}
DELETE /blacklist/{item_id}                                204: an artist or a track
DELETE /blacklist                                          the purge: {"deleted_count": n}
```

- **Adding twice is no error**: an entry is matched by its fingerprint (case, accents and punctuation ignored), so
  the second `POST` answers the entry already there, with no duplicate and no `409`.
- **A blank name is refused** (`422`): it would be saved under an empty fingerprint, matching no track.
- **Another user's entry is a `404`**, as an unknown one.

## A paid job is capped by the user's budget

All the users share one OpenRouter key: a user who queues paid jobs in a loop spends the owner's money. Before a paid
job is queued, the API sums what the user spent over each period that has a budget (#263).

```mermaid
flowchart TB
    P["POST of a paid job<br/>enrichment, taste build, discovery, exploration"] --> S["Sum the user's LLM usage<br/>since the start of each period"]
    S --> C{"Spend below<br/>every budget?"}
    C -- yes --> J["Job inserted: 202"]:::ok
    C -- no --> R["429 + Retry-After<br/>nothing queued"]:::fail
    R -. "figures" .-> L["WARNING log<br/>for the owner"]

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

- **Calendar periods, in UTC**: the day, and the ISO week from Monday 00:00. A period resets at a known time, so
  `Retry-After` is that date: the end of the latest period exceeded. Rolling windows would make it depend on when the
  old spend drops out.
- **A budget per user and per period**, in `museflow_llm_budget`; a period without a row takes the default of the
  settings (`MUSEFLOW_LLM_BUDGETS`: $2 a week, no daily cap). The owner sets them with `museflow llm budget`. A
  budget of 0 forbids any paid job.
- **`429`, not `402`**: no payment lifts the cap, only time does, and `Retry-After` is the header a client already
  reads for that.
- **The user never sees an amount**: the answer only says the quota is used up. The spend and the budget go to a
  WARNING log; the owner reads the usage with `museflow llm usage`.
- **The free jobs are not checked**: the history import and the history playlist call no LLM. Nor is the CLI: the
  owner runs it.

**The long jobs check it again before each paid step** (#333): an enrichment before each batch, a taste build before
each period and the reflection, the first included, as a job queued under the budget may start once another one spent
it. Over it, the job stops with what it paid saved and fails with `LLMBudgetExceededError`, the name of the `429`: the
client tells a spent quota from a failure, and the job queued again gets the `Retry-After`. A build keeps its
checkpoint, so that job resumes it; an enrichment is not queued again on its own. A playlist, a few cents, runs to its
end. The CLI passes no budget: the owner runs it.

**Accepted risk: the step that crosses the budget is paid.** The spend may end above the budget by one batch of an
enrichment, one step of a build, or one playlist, as only one job of each kind runs at a time. Two requests at once
read the same spend: the same bound holds.

Each LLM step also caps the tokens of one reply (`OPENROUTER_<STEP>__MAX_TOKENS`), so that a single runaway answer
cannot cost more than a few cents: see [the LLM pipeline](llm-pipeline.md#model-choice-per-step).

## Rate limits are shared in Redis

The API and the workers count against one Redis, so that a limit holds across processes (#346). Each key stores one
date, and one Lua script decides: GCRA, the generic cell rate algorithm.

```mermaid
flowchart TB
    H["hit: scope, subject, limit"] --> T["Read the key's date<br/>(empty queue: now)"]
    T --> N["Add one interval<br/>interval = period / hits"]
    N --> C{"Still within<br/>now + period?"}
    C -- yes --> A["Allowed: the date is saved<br/>expiring when the queue empties"]:::ok
    C -- no --> R["Refused, nothing saved<br/>back with the date it will be allowed"]:::fail

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

The date is when the queue of hits will be empty. With 10 hits per 15 minutes, each hit adds 90 seconds to it:

| Hits in a row | Answer |
|---|---|
| 1 to 10 | Allowed: the date ends at most 15 minutes ahead |
| 11th | Refused, allowed again in 90 seconds: one hit comes back every interval |
| None for 15 minutes | The key has expired: 10 hits allowed again |

- **GCRA, not a counter per window**: the whole state is one date, the wait before the next hit is exact, and the
  budget comes back one hit at a time. A fixed window gives it all back at once, and allows twice the limit across
  its boundary.
- **The port answers, the caller decides**: `hit` returns the date a refused hit will be allowed; `hit_all` takes a
  hit in several limits in one script, all or none; `reserve` takes the next slot even a later one, for a caller that
  waits; `refund` gives back a hit taken before the outcome was known; `postpone` refuses every hit for a delay a
  remote service asked for. The authentication refuses with a `429`, the Spotify calls wait for their slot.
- **One clock**: the script reads Redis's `TIME`, so processes whose clocks differ agree. Redis runs one script at a
  time: two hits never read the same date.
- **No subject in clear**: a key is `<prefix>:rate_limit:<scope>:<sha256 of the subject>`, the subject being an email
  or an address. A key expires once its queue is empty: nothing to purge.
- **Redis unavailable** raises `RateLimiterUnavailableError`; each caller chooses whether it refuses or goes on.
- **One logical Redis**: several independent ones would each count apart. A deployment that cannot lose it makes it
  highly available (Sentinel, or a managed service); losing its keys in a failover only resets the limits.

### The authentication routes (#264)

```mermaid
flowchart TB
    L["POST /users/login"] --> H{"hit_all login:email_ip,<br/>login:email, login:ip"}
    H -- "one full" --> L429["429 + Retry-After<br/>nothing taken,<br/>no password hashed"]:::fail
    H -- "all taken" --> V{"Password right?<br/>(unknown email: no)"}
    V -- no --> L401["401<br/>the hits stay"]:::fail
    V -- yes --> G["refund the 3 hits"] --> L200["200 + token<br/>nothing counted"]:::ok

    R["POST /users/register,<br/>/users/password/reset<br/>or /users/me/email"] --> RH{"hit email:ip,<br/>then email:recipient"}
    RH -- refused --> R429["429 + Retry-After"]:::fail
    RH -- taken --> C["send the link or the notice<br/>202 either way"]

    P["PUT /users/me/password,<br/>POST /users/me/email,<br/>DELETE /users/me<br/>current_password"] --> PH{"hit account_change:user"}
    PH -- refused --> P429["429 + Retry-After<br/>no password hashed"]:::fail
    PH -- taken --> PV{"Current password right?"}
    PV -- no --> P403["403<br/>the hit stays"]:::fail
    PV -- yes --> PG["refund the hit"] --> P200["202 or 204, the change<br/>made or its link sent"]:::ok

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

| Key | Counts | Default (`MUSEFLOW_RATE_LIMIT_*`) | Stops |
|---|---|---|---|
| `museflow:rate_limit:login:email_ip:<sha256>` (the email and the address) | failed logins | 10 per 15 min | guessing one account's password from one address |
| `museflow:rate_limit:login:email:<sha256>` | failed logins | 100 per hour | a botnet guessing one account's password from many addresses |
| `museflow:rate_limit:login:ip:<sha256>` | failed logins | 30 per 15 min | one address trying a common password on many accounts |
| `museflow:rate_limit:email:ip:<sha256>` | every registration, reset or email change | 5 per hour | one address sending emails to many others, bogus registrations bouncing |
| `museflow:rate_limit:email:recipient:<sha256>` | every registration, reset or email change | 3 per hour | flooding one mailbox from many addresses, through any route |
| `museflow:rate_limit:account_change:user:<sha256>` (the user id) | wrong current passwords | 5 per 15 min | whoever holds a stolen access token guessing the password to take the account over, or delete it |

- **Take first, give back on success.** Each login attempt takes a hit in its three limits before the password is
  hashed; a right password gives them back (`refund`, one interval off the date). A hit is atomic, a check followed by
  a hit is not: attempts sent at once would all pass the check before any of them counted. The three are taken in one
  script, all or none, so a burst of refused attempts holds no room in the other limits and cannot refuse an attempt
  that has room (#382). Only failures count in the end, an unknown email as a wrong password, so the `429` reveals no
  account either.
- **10 per 15 minutes is a capacity, not a pace**: ten failures in ten seconds are all answered; the 11th waits 90
  seconds, then one attempt comes back every 90 seconds. A user who mistypes twice never waits.
- **The strict limit is per email and address**: someone failing on purpose fills their own budget, not the owner's,
  who logs in from another address. The limit per email alone is loose, against a botnet spread over many addresses.
- **The email counts lowercased**: otherwise each spelling of it would get its own budget.
- **An IPv6 address counts by its /64**: a provider hands a whole /64 to each subscriber, who could take a new address
  for each attempt.
- **The emails' limits are shared** by the routes that email a typed address: a mailbox gets a few emails an hour,
  whichever route sends them. The limit per client address is a guard of the routes, as the address is the
  request's; the limit per recipient is counted in the use case. The account change checks the current password in
  `verify_user_password`, which only the route calls: an admin changing a user from the CLI knows no password.
  Accepted risk: someone asking emails on purpose fills an address's budget, keeping its owner from registering or
  resetting their password for an hour; a stricter limit per recipient and client address, as the login's, would
  spare them.
- **Fail closed**: Redis down answers `503` on these routes, as unlimited attempts would open them to guessing.
- **The address comes from the proxy**: nginx sets `X-Forwarded-For` to the address it sees, replacing any the client
  sent, since uvicorn reads the leftmost one. Behind another load balancer, nginx needs its `real_ip` module to take
  the client's address from it, or every client shares the balancer's budget.
- **Accepted risk: a lockout of one account.** Someone failing on purpose 100 times an hour, from many addresses, fills
  the limit per email and keeps its owner out. A cookie per device that logged in before (OWASP's device cookies)
  would let the owner through; not worth it while the API serves a family.
- **A borrowed hit**: during the hash of a right password (about 100 ms), its hits are taken. An 11th attempt sent at
  that very moment is refused although the 10th succeeds.

### The Spotify calls (#268)

```mermaid
flowchart TB
    S["make_api_call<br/>(any process)"] --> H{"reserve provider:spotify<br/>within HTTP_MAX_RETRY_WAIT"}
    H -- "reserved" --> Z["sleep until the slot starts"] --> C["Call Spotify"]
    H -- "Redis down" --> C
    H -- "slot too late,<br/>nothing taken" --> X["ProviderRateLimitExceededError<br/>Spotify not called"]:::fail
    C -- 2xx --> OK["Answer"]:::ok
    C -- "429 + Retry-After" --> P["postpone: every process<br/>waits the Retry-After"] --> W2{"Within the max wait?"}
    W2 -- yes --> R["sleep, then retry"] --> H
    W2 -- no --> X

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

- **Spotify limits the application**, its client ID, not each user: the key is
  `museflow:rate_limit:provider:spotify:<sha256 of the client ID>`, one budget for the API, the CLI and every worker.
- **Paced before, told after**: a reservation before each call spreads them out (`SPOTIFY_RATE_LIMIT`, 100 per 30
  seconds); a `429` remains the truth, its `Retry-After` handed to every process by `postpone`, even when the one that
  got it gives up.
- **A slot reserved, not polled for** (#373): each call takes the next free slot in one Redis call and sleeps until it
  starts, so the waiters are served in the order they asked and the longest wait is known before sleeping. Polling
  with `hit` woke every waiter at the same date, one got the slot and the others asked again: about 4 Redis calls per
  Spotify call at a concurrency of 16, and a wait no cap bounded, each sleep being short.
- **Accepted risks of a reservation**: a slot whose call never comes (a task cancelled while it waits) is lost, never
  given back: fewer calls than the budget allows, never more. A `429` moves no slot already handed out: those calls
  meet it too, and their retry reserves after the pause.
- **The rate is measured**: Spotify doesn't publish it; 100 searches in 2 seconds met no `429`, 250 in a row met a
  few, all retried after their `Retry-After`.
- **After a pause, no burst**: `postpone` fills the queue to the brim, so the calls start again one interval apart.
- **Fail open**: Redis down, the calls go on as each process did before #268, their `429`s retried by the process
  that got them; Spotify's own limit still holds. The adapter then leaves the limiter alone for 30 seconds: an outage
  costs neither a timeout nor a warning per call.
- **Out of scope**: the token endpoint (`accounts.spotify.com`), few calls on another host.

### The OpenRouter calls: nothing to share (#374)

```mermaid
flowchart TB
    C["complete<br/>(any process)"] --> O["Call OpenRouter"]
    O -- 2xx --> OK["Answer"]:::ok
    O -- "429, or 402 in flight,<br/>+ Retry-After" --> W{"Within the max wait?"}
    W -- yes --> R["wait the Retry-After once,<br/>then retry"] --> O
    W -- no --> X["LLMRateLimitError<br/>the job stops"]:::fail
    O -- "402 / 403 budget spent<br/>(key cap, balance)" --> K["LLMCreditsExhaustedError<br/>ERROR log for the operator"]:::fail

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

All the workers share one OpenRouter key, yet no limiter guards it: measured, there is no rate to share.

- **Measured, not assumed**: 232 completions on 2026-12-01 (about $0.035) met no `429`, at 4, 16 and 32 calls in flight
  on a flash model (about 2,100 calls a minute) as at 4 on a preview model. Production sends a few: the LLM calls of a
  job run one after the other, so the calls in flight are at most the worker slots running a paid job.
- **OpenRouter has no request rate for paid models**: it spreads the load over the providers of a model, and falls
  back to another when one is full. A shared limiter would need a rate to enforce, and none is published.
- **What the key does share is money**: its credit cap, never reset, stops every user's paid jobs at once. The
  [budget](#a-paid-job-is-capped-by-the-users-budget) caps each user per period, not their sum over time; the client
  logs the spent key as an `ERROR` for the operator.
- **A `402` can be transient**: when the requests in flight would spend more than the credits left, OpenRouter refuses
  the next one with a `Retry-After`, waited as a `429`'s. Without it, the `402` is final, as OpenRouter documents.

## API conventions

Set by #252, so that every route answers the same way.

### Errors: problem details (RFC 9457)

Each domain exception maps to a status code; the routes catch none. The body is a *problem details* object:

```json
{
  "type": "about:blank",
  "title": "Conflict",
  "status": 409,
  "detail": "A job of this kind is already pending or running",
  "instance": "/api/v1/tracks/streaming-history"
}
```

| Status | When |
|---|---|
| `400` / `422` | A malformed request: `errors` lists where and why, never the value sent, which may be a password |
| `401` | No valid access token |
| `403` | An inactive account, or a wrong current password on an account change or deletion: the access token is fine |
| `404` | Not found, **or another user's**: a client never learns that an ID exists |
| `409` | A conflict with the current state: a job of this kind already running |
| `429` | A rate limit (#264), or the user's LLM quota used up (#263), with `Retry-After` |
| `500` | Anything unmapped: a generic body, the traceback in the logs only |
| `502` / `503` | A provider called inside the request still fails past its adapter's retries (`ProviderRequestError`), or rate limits it: nothing was changed. Also `503` when the rate limiter of the authentication cannot answer |

### Pagination: offset, then cursor where a collection grows

- **Offset by default**: `limit` and `offset`; the response holds `items`, `total`, `limit`, `offset`.
- **No offset for the unrated tracks (#257)**: a rated track leaves the list, so an offset would skip tracks. It
  takes a `limit` only and answers a plain list: the client rates it, then asks again.
- **Cursor for the tracks (#259)**: thousands of rows, where an offset re-reads every skipped one. The response holds
  a `next_cursor` instead of a `total`. Detailed below.
- **No page for the stats (#256)**: a ranking takes a `limit` only, up to 200 rows.

```json
{"items": [], "total": 134, "limit": 20, "offset": 40}
{"items": [], "next_cursor": "eyJrIjoi4oCmIiwiaWQiOiLigKYifQ"}
```

#### The cursor of the tracks (keyset)

```mermaid
flowchart TB
    P1["Page 1<br/>ORDER BY name, id<br/>LIMIT 21"] --> K["Its last track:<br/>(Creep, 7f3…)"]
    K --> C["next_cursor:<br/>that key, as base64 JSON"]
    C --> P2["Page 2<br/>WHERE (name, id) > (Creep, 7f3…)"]
    I["A track added meanwhile"] -. "sorted before the key:<br/>no page shifts" .-> P2
```

- **A key, not a count**: a page starts after the last track read. An offset counts rows: a track added before the
  page shifts it, and the database reads every row it skips.
- **One more than asked**: 21 rows read for 20 tells whether a next page exists, without a `COUNT` of the rest.
- **The index `(user_id, name, id)`** gives the sort: a page starts at its key, instead of sorting all of the user's
  tracks each time.
- **Opaque, unsigned**: the client only sends it back. It holds the user's own values, and every query keeps its
  `user_id`: a forged one only moves where their own search starts; an unreadable one is a `422`. The filters are not
  in it: the client sends the same ones from page to page.
- **No relevance order**: a sort by relevance depends on the search typed, so no index holds it; it would page by
  offset instead.
- **A showcase choice, made knowingly**: a library of a few thousand tracks pages fine by offset. The cursor is
  built here to learn it, where it would matter first if the volume grew.

### The contract: `openapi.json` (#376)

```mermaid
flowchart TB
    A["A route or an API schema changes"] --> M["make openapi<br/>writes openapi.json"]
    M --> T{"Test: the file<br/>matches the app?"}
    T -- no --> F["The CI fails"]:::fail
    T -- yes --> G["openapi.json committed,<br/>on GitHub"]:::ok
    G -. "a sync API issue,<br/>on purpose" .-> W["The web client fetches it<br/>at the commit it pins"]
    W --> TY["Its types are generated"]

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

The web client, in its own repository, generates its API types from the schema committed here.

- **Committed, not served**: the client builds against a file in the repository, never against a running API, so it
  builds without the stack running.
- **Pinned at a commit**: the client records the SHA of the commit it fetched the file from. Work in progress here never
  reaches it; moving to a newer schema is a "sync API" issue on the client, done on purpose, when its types change.
- **Regenerated at the commit, checked by the tests**: a pre-commit hook runs `make openapi` when the code changes and
  fails the commit when the file did, to be added; a test compares the file to the schema the app serves, so a route
  changed without it still fails the suite.

## What stays out

- **Microservices**: one application, three entrypoints. The ports are where it would split.
- **A Celery result backend, SSE, progress percentages**: the jobs table and polling cover the need, until a web
  client wants the progress live (#401).
- **Celery retrying an LLM failure**: the adapter already retries what a new call may fix. Past it (credits out, a long
  rate limit), more tries would hold a worker for nothing: the job fails, and the next one resumes.
- **Migrations in production**: the single `initial` migration is still regenerated during development
  ([Data model](data-model.md)); a handful of family users can re-import.
