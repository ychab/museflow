# API and workers

Epic #271 opens MuseFlow, a CLI, to a few users through an API: five at most, the cap Spotify puts on an app in
development mode. The long flows (enrichment, taste profile build, playlist creation, history import) run as
background jobs on Celery workers. It is a learning showcase: a production-like stack rather than the leanest one.

This page holds the decisions every sub-issue relies on; each section names the issue that builds it. The
[rate limits](rate-limits.md) and the [API conventions](api-conventions.md) have their own pages.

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
| Shared state | Redis: one [rate limiter](rate-limits.md) (#346), for the authentication routes (#264) and Spotify (#268) | PostgreSQL: a counter written on every request belongs in memory |
| Job state | A `jobs` table (#261), [polled](system-design/api-and-long-work.md) | A Celery result backend: keyed by task, expiring, unaware of users |
| Publishing a job | A relay reads the `jobs` table (#261) | The API publishing after its commit: a crash in between loses the message |
| Files | A storage port on a named volume (#249) | A cloud bucket: a cost for now, one more adapter later |
| Task queues | Two, [by who waits](system-design/api-and-long-work.md#two-queues-by-who-waits): batch and interactive | One queue: a playlist would wait behind an enrichment |
| In front of the API | An nginx reverse proxy (#304): the only service a client reaches, capping the request bodies | Uvicorn facing the clients: it receives a body whole before any check |
| Services | One application, three entrypoints | Microservices: out of scope, see [lessons learned](../product/lessons-learned.md#if-it-grew-services-not-one-app) |

## Jobs

A long flow runs as a job, out of the request, and the client polls it:
[Splitting the API from long work](system-design/api-and-long-work.md#in-museflow). The contract of a job:

- **Typed per kind**: `GET /jobs/{id}` documents the input and the result of each kind of job (#265).
- **A failed job carries a stable code**, mapped from the error by the worker, with `retry_at` when waiting fixes it
  (the LLM budget). The API adds the message for the code when it answers, so a message fixed later holds for the
  jobs failed before. An unexpected error gives a generic code, never its internals.

### Delivery and retries

- **At least once.** A message is acknowledged once its task is over (`acks_late`): a worker that dies leaves it to
  another, and a task whose broker connection drops is cancelled, as its message comes back to another worker. A task may then run twice, so **every task is idempotent**: it starts its job by a compare-and-swap, and the
  use cases resume from their checkpoints.
- **Retries**: transient errors only, with backoff; an expected failure ends the task normally
  ([Retries](system-design/retries.md#in-museflow)).
- **Unexpected failures go to a dead-letter queue**, `museflow.dead_letter`, read with `make broker-dead-letters`: only
  what needs an operator lands there.
- **A consumer timeout per queue** catches a worker that hangs: 2 hours for the batch queue (a first enrichment of 10,000
  tracks takes 35 minutes), 15 minutes for the interactive one.

### The relay: the jobs table is the outbox

Committing the job and publishing its message are two writes to two systems, with no transaction across them. If the
API published after its commit, a crash in between would leave the job `pending` with no message, for good.

So the API only commits the job, with an empty `published_at` and a `pg_notify`. A **relay**, a process of its own,
publishes the jobs whose `published_at` is empty, then sets it: the pattern is called a *transactional outbox*.

- **Woken by `LISTEN/NOTIFY`**, sent on commit only. A 5-second poll catches a notification missed.
- **Publishes out of any transaction**, each message confirmed by RabbitMQ. A failed publish waits for the next round.
- **Under the trace of the request**, saved with the job: the outbox would break it otherwise
  ([Traces](logging.md#traces)).
- **A single relay** (the `relay` service, `make run-relay`). Several would need a [lease](system-design/leases-and-fencing-tokens.md); at a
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

A worker starts its job by a [compare-and-swap](system-design/compare-and-swap.md), `UPDATE … SET status = 'running' WHERE status = 'pending'`: of two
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
  ([Unit of work](system-design/unit-of-work.md)).

## Progress goes to the logs

The worker writes the progress events of the use cases to the logs, at `INFO`, counts only
([Logging & output](logging.md)): an operator follows a job with `docker compose logs`. The client sees the status;
tracing a request across the API, the broker and the worker comes with #269.

## Files go through the storage port

An upload can't travel in a task message: the API stores it through `FileStoragePort` (#249), on a volume the workers
share, and the job's input says where. The streaming history export (#265) is a zip archive, untrusted input:

```mermaid
flowchart TB
    UP["The upload"] --> API{"API: size, signature,<br/>directory, history files"}
    API -- "refused" --> R1["415, 413, 422:<br/>nothing stored"]:::fail
    API -- "looks right" --> ZIP[["history/{job_id}/archive.zip<br/>as is"]]
    ZIP --> WK{"Worker: extracts,<br/>counting the bytes"}
    WK -- "over a cap" --> R2["Job failed:<br/>archive_invalid"]:::fail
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
| A zip bomb | Worker | The job `failed`, `archive_invalid` |
| A path climbing out (`../`, absolute) | Worker | Nothing: the file is kept under its name |
| No streaming history file in it | API, from the archive's directory | `422`, nothing stored |

**Left behind, then swept.** The API dying between storing the archive and committing its job leaves the archive
behind, and a job failed after its last try keeps its files: [the sweep](system-design/api-and-long-work.md#the-sweep-what-no-attempt-is-left-to-do-299)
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

## The long flows as jobs

A try that dies leaves what it saved, and the next one resumes from there:
[Checkpoints](system-design/checkpoints.md#in-museflow).

### The enrichment

The enrichment (#262) is the first job that pays an LLM: `POST /tracks/enrichment` queues it, with the fields to fill
(genres, moods, sung languages, all by default). It runs the use case of `museflow enrich tracks`.

- **No `force`, no `limit`** through the API: both would break the resume
  ([Checkpoints](system-design/checkpoints.md#the-enrichment-the-data-is-the-checkpoint-314)).
- **A `reset` redoes the enrichment** (#313): the fields asked for are cleared on every track of the user when the job
  is queued, in the transaction of its insert. A job already active fails the insert (`409`) and the tags stay as they
  were; once queued, the job resumes from the tracks still empty, like any other, and the reset is paid once. Until
  the job is done the tracks have no tags, and a taste build run meanwhile sees them empty; the old tags are lost,
  short of `museflow enrich export` before. **Accepted risk**: a job stopped by the
  [budget](#a-paid-job-is-capped-by-the-users-budget) leaves the tracks it did not reach empty until a job after the
  period; the route asks to queue a reset with budget ahead.
- **Neither the model nor the batch size**: they set the cost, the owner's call, in the settings.
- **A job with nothing to enrich** is refused (`409`): no track lacks the fields asked, short of a `reset`.

**The cost stays with the owner.** The job's result counts the tracks enriched and the batches failed, never an
amount: the worker logs the cost of each try, and records it in `museflow_llm_usage`, read with
`museflow llm usage`. A process killed loses at most the batch in flight: the usage is saved with each batch (#312),
and the [budget](#a-paid-job-is-capped-by-the-users-budget) sums it.

### The taste profile build

The build (#266) is the second paid job: `POST /taste-profiles` queues it, with the title, the name (the title as a
slug by default) and whether to seed it with rated tracks only. It resumes from its checkpoint, and a lease keeps two
builds off one profile ([Checkpoints](system-design/checkpoints.md#the-taste-build-an-explicit-checkpoint-322)).
The state of the profile tells what the request does:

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

- **Only the title, the name and `rated_only`** through the API: the seed cap, the batch size and the models set the
  cost, the owner's call, in the settings.

### The playlists

Creating a playlist (#267) is the first job that writes outside our database: `POST /playlists/discovery`,
`/playlists/exploration` and `/playlists/history` each queue one, on the interactive queue. The client polls the job,
then reads the playlist by the `playlist_id` of its result. A try that dies is found again, or starts over
([Checkpoints](system-design/checkpoints.md#the-playlist-found-again-or-started-over-326)).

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
GET    /tracks/unrated?source=history|discovery&artist=&limit=&offset=   the next tracks to rate
PUT    /tracks/{track_id}/rating {"score": 8}                            rate it, or rate it again
PUT    /tracks/{track_id}/rating/skip                                    never ask for its rating again
DELETE /tracks/ratings?source=history|discovery|all                      clear the ratings of a source
```

- **The unrated tracks**: the history ones the most played first, without those whose rating was skipped for good,
  and can be narrowed to one `artist`; the discovery ones the newest first. Each track carries its provider links,
  so that the client opens it there: playback on a device stays CLI-only.
- **Rating and skipping are idempotent** (`204`), and rating a skipped track clears its skip; another user's track is
  a `404`. Clearing the ratings of a source, as the CLI `--reset`, makes its tracks unrated and no longer skipped.
  Its `source` has no default, `all` included: an empty call must not clear every rating.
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

## What stays out

- **Microservices**: one application, three entrypoints. The ports are where it would split.
- **A Celery result backend, SSE, progress percentages**: the jobs table and polling cover the need, until a web
  client wants the progress live (#401).
- **Migrations in production**: the single `initial` migration is still regenerated during development
  ([Data model](data-model.md)); a handful of family users can re-import.
