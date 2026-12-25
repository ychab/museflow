# API and workers

Epic #271 opens MuseFlow, a CLI, to a few users through an API: five at most, the cap Spotify puts on an app in
development mode. The long flows (taste profile build, playlist creation, history import) run as background jobs on
Celery workers. It is a learning showcase: a production-like stack rather than the leanest one.

This page holds the decisions every sub-issue relies on; each section names the issue that builds it. The
[API conventions](api-conventions.md) have their own page; the principles behind the choices are taught in
[System design](../system-design/index.md).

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
        RD[("Redis<br/>rate limits,<br/>job progress")]
        VOL[["file storage<br/>volume, or an external<br/>S3 bucket"]]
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
    API -- "rate limits,<br/>reads the progress" --> RD
    WK -- "Spotify limiter,<br/>writes the progress" --> RD
    API -- "writes" --> VOL
    WK -- "reads" --> VOL
    WK --> EXT
    WK -- "a job ended" --> PUSH["Push services<br/>of the browsers"]
```

| Concern | Choice | Rejected, and why |
|---|---|---|
| Task queue | Celery | A custom queue: retries, acknowledgements and dead letters to rewrite. Lighter ones (arq, Dramatiq): Celery is the one most codebases use |
| Broker | RabbitMQ | Redis: a dead worker's task comes back only after a visibility timeout, where RabbitMQ redelivers it at once |
| Shared state | Redis: one [rate limiter](../system-design/rate-limiting.md#in-museflow) (#346), for the authentication routes (#264) and Spotify (#268), and [the progress of the jobs](#progress-goes-to-the-logs-and-to-the-client) (#560) | PostgreSQL: a counter written on every request, or a step nothing depends on, belongs in memory |
| Job state | A `jobs` table (#261), [polled](../system-design/api-and-long-work.md) | A Celery result backend: keyed by task, expiring, unaware of users |
| Publishing a job | A relay reads the `jobs` table (#261), [the outbox](../system-design/transactional-outbox.md) | The API publishing after its commit: a crash in between loses the message |
| Files | A storage port (#249): a named volume, or [a bucket](#on-a-bucket-in-production) through the S3 API (#511) | A volume only: in production, the pods would share a disk |
| Task queues | Two, [by who waits](../system-design/api-and-long-work.md#two-queues-by-who-waits): batch and interactive | One queue: a playlist would wait behind a taste build |
| In front of the API | An nginx reverse proxy (#304): the only service a client reaches, capping the request bodies | Uvicorn facing the clients: it receives a body whole before any check |
| Services | One application, three entrypoints | Microservices: out of scope, see [lessons learned](../product/lessons-learned.md#if-it-grew-services-not-one-app) |

## Jobs

A long flow runs as a job, out of the request, and the client polls it:
[Splitting the API from long work](../system-design/api-and-long-work.md#in-museflow). The contract of a job:

- **Typed per kind**: `GET /jobs/{id}` documents the input and the result of each kind of job (#265).
- **A failed job carries a stable code**, mapped from the error by the worker, with `retry_at` when waiting fixes it
  (the LLM budget). The API adds the message for the code when it answers, so a message fixed later holds for the
  jobs failed before. An unexpected error gives a generic code, never its internals.

### Publishing

The API commits the job, a relay publishes it: [Transactional outbox](../system-design/transactional-outbox.md#in-museflow).

### Delivery

At least once, to idempotent workers, one message at a time per process:
[Message queues](../system-design/message-queues.md#in-museflow).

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
  ([Unit of work](../system-design/unit-of-work.md)).

## Progress goes to the logs and to the client

```mermaid
flowchart LR
    UC["Use case<br/>in the worker"] -- "progress events" --> C{{"composite"}}
    C -- "a line per step" --> LOG["Logs<br/>for the operator"]
    C -- "the current step" --> RD[("Redis")]
    RD -- "running jobs only" --> API["GET /jobs<br/>GET /jobs/{id}"]
```

The operator follows a job with `docker compose logs` ([Logging & output](logging.md)), the client with the `progress`
of the job it polls (#560): `{step, attempt, done, total}`.

- **Values, no text**: the client words the step in its language. `done` and `total` come with a step that has a count
  (the periods of a taste build, the tracks of an import), `attempt` with a step that a discovery or an
  exploration may run again.
- **In Redis, not on the job's row**: PostgreSQL keeps what the application acts on (the status, the heartbeat, the
  checkpoint of a build). Nothing depends on the progress: lost, it only leaves the client without a step for a while.
- **Never worth a failure**: with Redis down, the job goes on and its read answers `progress: null`.
- **A step stays until the next one starts**, so that the client has one to show between two.
- **`null` is a normal answer**: before the first step (an import downloads and extracts its archive first), for a
  history playlist, which has no step, just after a job is resumed, when a step stays silent for longer than
  `MUSEFLOW_WORKER_JOB_STALLED_AFTER`, and once the job ended.

**Accepted risk: a dead worker's last step shows until its job is resumed**, which clears it, or given up. With Redis
down when it is resumed, it shows until the next step. No fix is planned: the next step puts it right.

## The end of a job is pushed

A long job outlives the user's attention: when it ends, done or failed, each device where they turned the
notifications on shows a Web Push one, even with the app closed (#535). An email would go unread; SSE (#401) needs the
app open. Off without a VAPID key (`WEB_PUSH_VAPID_PRIVATE_KEY`).

```mermaid
flowchart LR
    WK["Worker, or the sweep"] -- "1. ends the job" --> PG[("PostgreSQL")]
    WK -- "2. the subscriptions of<br/>the user's live sessions" --> PG
    WK -- "3. encrypted, signed" --> PS["Push service<br/>of each browser's vendor"]
    PS -- "even with the app closed" --> D["The user's devices"]
```

- **The text belongs to the client**: the push carries `{kind, job_id, status}` only, and the client's service worker
  writes it in the user's language.
- **One subscription per session**, sent by the client with `PUT /users/me/push-subscription`: a logout ends it. An
  expired session gets nothing. The 20 last updated at most: nothing caps the sessions of a user.
- **Only who ended the job announces it**: an attempt that finds it ended elsewhere stays silent, and so does an error
  that will be retried.
- **The push service reads nothing**: the content is encrypted for the device alone, and the server signs with its
  VAPID key, so that nobody else can push to its users. The push service sees the device's address and the time.
- **The server calls an address its user gave**: only the push services of an allowed list
  (`WEB_PUSH_ENDPOINT_ORIGINS`), checked at the subscription and again before each send, with no redirect followed.
- **`httpx`, not `pywebpush`**, whose async call follows redirects with no way to refuse them. `http-ece` encrypts and
  `pyjwt` signs.

| When it fails | What happens |
|---|---|
| The push service answers `404` or `410` | The subscription is deleted |
| It is down, too slow, or refuses | A warning in the logs, no second try: the job's status is already saved, and never changes |
| The device is switched off | The push service keeps the notification for 24 hours |
| The worker dies between the job's end and the send | **Accepted risk**, for good: the notification is lost, the job stays right |

??? example "From the subscription to the notification, step by step"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "device", "name": "Device", "sub": "browser, service worker", "color": "teal"},
        {"id": "push", "name": "Push service", "sub": "of the browser's vendor", "color": "amber"},
        {"id": "api", "name": "API", "sub": "FastAPI", "color": "green"},
        {"id": "db", "name": "PostgreSQL", "sub": "jobs, subscriptions", "color": "indigo"},
        {"id": "worker", "name": "Worker", "sub": "or the sweep", "color": "teal"}
      ],
      "steps": [
        {"phase": "1. The device subscribes"},
        {"note": "device", "text": "The user allows the notifications", "style": "check"},
        {"from": "device", "to": "api", "text": "<code>GET …/push-subscription/public-key</code>"},
        {"from": "device", "to": "push", "text": "Subscribes with the server's public key", "detail": "Gets an address; the browser makes the keys that decrypt"},
        {"from": "device", "to": "api", "text": "<code>PUT …/push-subscription</code>: the address and the keys"},
        {"from": "api", "to": "db", "text": "Saves them on the session, if the push service is on the allowed list"},
        {"phase": "2. A job ends"},
        {"from": "worker", "to": "db", "text": "Commits the end of the job", "detail": "Ended elsewhere: stops here, nothing is announced twice"},
        {"from": "worker", "to": "db", "text": "Reads the subscriptions of the user's live sessions"},
        {"from": "worker", "to": "push", "text": "Sends <code>{kind, job_id, status}</code> to every device at once", "detail": "Encrypted for the device, signed by the server, outside any transaction"},
        {"from": "push", "to": "device", "text": "Delivers it, even with the app closed"},
        {"note": "device", "text": "The service worker writes the text and shows it", "style": "done"},
        {"phase": "3. The device is gone"},
        {"from": "push", "to": "worker", "text": "<code>404</code> or <code>410</code>: subscription unknown", "style": "fail"},
        {"from": "worker", "to": "db", "text": "Deletes the subscription at this address", "detail": "One the device replaced meanwhile has another address: kept"}
      ]
    }
    </script>
    </div>

## Files go through the storage port

An upload can't travel in a task message: the API stores it through `FileStoragePort` (#249), on a volume or
[a bucket](#on-a-bucket-in-production) the workers share, and the job's input says where. The streaming history export
(#265) is a zip archive, untrusted input:

```mermaid
flowchart TB
    UP["The upload"] --> API{"API: token, size, signature,<br/>directory, history files"}
    API -- "refused" --> R1["401, 415, 413, 422:<br/>nothing stored"]:::fail
    API -- "looks right" --> ZIP[["history/{job_id}/archive.zip<br/>as is"]]
    ZIP --> WK{"Worker: extracts,<br/>counting the bytes"}
    WK -- "over a cap" --> R2["Job failed:<br/>archive_invalid"]:::fail
    WK -- "history files only" --> FILES[["its own disk:<br/>{rank}/{name}"]]
    FILES --> IMP{"The import use case:<br/>reads them, counting"}
    IMP -- "too many plays<br/>and skips" --> R2
    IMP -- "saved" --> DEL["Job ended:<br/>history/{job_id}/ deleted"]

    classDef fail stroke:#b42318,stroke-width:2px
```

- **The access token is checked before the archive is received**: FastAPI reads a form whole before it solves the
  dependencies, so the tracks' routes check the token's signature and expiry first (`api/routing.py`), and an
  anonymous client can't make the API receive 100 MB; the proxy, which buffers the body, still does. The session is
  checked after the body, against the database. **Accepted risk**, for good: an archive sent with a token whose session
  ended by a logout is still received, until the token expires.
- **The API checks what it can without extracting**, then stores the archive as is. The name and the media type,
  chosen by the client, prove nothing and are not checked; the zip signature and a readable central directory turn a
  wrong file away before it is stored, in the use case that queues the job. The cap,
  100 MB, leaves room: an export of a decade weighs about 12. The entries are counted before the directory is read,
  off the event loop: a directory of millions of empty entries would hold the API for seconds.
- **The worker extracts it, one file at a time,** through the `extract_history_archive` use case, which
  `tracks history --archive` runs as well, within the same caps. The caps count the bytes really decompressed, never the sizes the
  archive declares, which a zip bomb fakes: 100 MB a file (the import reads each whole), 1 GB in all, 1,000 entries.
- **The import takes 500,000 plays and skips** (`MUSEFLOW_HISTORY_IMPORT_MAX_ENTRIES`), counted while the files are read,
  before anything is saved or purged. It holds them all in memory, and the caps on the sizes let millions of small
  entries through; a heavy listener needs over ten years to reach it. **Accepted risk**: an export forged with
  500,000 different tracks, all with very long names, still takes 1.5 GB and may have the worker killed; the database
  is not affected.
- **The JSON's nesting is checked before it is read**: a first pass over the events of `ijson`, which builds
  nothing, refuses a file nested deeper than a history entry needs. `ijson.items` builds the path of every value:
  about 1 GB for a file of 40 KB nested 20,000 levels deep. Numbers come as floats, not decimals: an integer too large
  then fails in the parser, where one of 4,301 digits crashed the worker. The two passes read 100,000 entries in about
  1.5 s, against 0.8 s for `ijson.items` alone.
- **An entry's path is never used**, only its file name: `../../` leads nowhere. Each file goes in a folder of its
  rank in the archive, so two files of the same name, from two folders, are both kept: the import skips the plays
  saved twice.
- **The extracted files never go back to the storage**: they stay in a temporary directory of the worker, deleted with
  the try. **Accepted risk**: a worker killed meanwhile leaves them on its disk.
- **The archive is deleted when the job ends**, done or failed for good. A transient error keeps it for the next try,
  which extracts it again.

| A bad upload | Caught by | The client sees |
|---|---|---|
| No access token, or an invalid or expired one | API, before reading the body | `401` |
| Not a zip, unreadable | API | `415` |
| A body over 100 MB | Proxy, before reading it | `413` |
| Over 1,000 entries | API | `413` |
| An import already pending or running | The unique index | `409`; the archive is deleted |
| A zip bomb | Worker | The job `failed`, `archive_invalid` |
| Too many plays and skips | Worker | The job `failed`, `archive_invalid` |
| A file nested too deep, an integer too large | Worker | The job `failed`, `history_invalid_format` |
| A path climbing out (`../`, absolute) | Worker | Nothing: the file is kept under its name |
| No streaming history file in it | API, from the archive's directory | `422`, nothing stored |

A storage that does not answer is no fault of the upload: the API answers `503` and queues nothing, the worker retries
as for a database that is down.

**Left behind, then swept.** The API dying between storing the archive and committing its job leaves the archive
behind, and a job failed after its last try keeps its own: [the sweep](../system-design/api-and-long-work.md#the-sweep-what-no-attempt-is-left-to-do-299)
deletes both, an hour after their last write.

**The proxy** (`conf/docker/nginx/default.conf`) is the only service of the stack with a published port. A body
over 1 MB is refused (`413`, a problem details body as the API's), over the archive cap on the upload route: from its
`Content-Length` before reading it, or as soon as it crosses the cap without one. It sets read timeouts against slow
clients, and receives a body whole before passing it on, so that a slow upload holds no API worker. The API trusts it
with the size of a body, and reads an upload whole: it is never reached without the proxy. The archive cap is a constant of
the [API contract](api-conventions.md#the-contract-openapijson-376), which the proxy's configuration repeats.
It looks up the app's address through Docker's DNS again every few seconds: a recreated app container gets a new
address, which a proxy resolving it once at startup would keep calling, answering `502` until it restarts.

### On a bucket, in production

`MUSEFLOW_FILE_STORAGE=s3` sends the uploads to a bucket instead of the volume (#511), under the same key,
`<user_id>/history/<job_id>/archive.zip`. Any service speaking the S3 API will do: only the settings name one
(`S3_*` in [`.env.example`](https://github.com/ychab/museflow/blob/main/.env.example)). Production uses Cloudflare R2.

Three levels delete a file, each catching what the one before missed:

```mermaid
flowchart TB
    W["The worker, when the job ends"] -- "a dead process,<br/>a job out of retries" --> S["The sweep,<br/>an hour after the last write"]
    S -- "the workers down,<br/>the storage unreachable" --> L["The bucket's lifecycle rule,<br/>after 3 days"]
```

The bucket, set up once by hand:

1. **A bucket for the uploads alone**, private: the sweep lists all of it, and the rule deletes anything old. On R2,
   pick the **European Union** jurisdiction, which can't be changed later; its endpoint is
   `https://<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`.
2. **A lifecycle rule** deleting the objects older than 3 days, on the whole bucket. R2 may take one more day to apply
   it. The rule knows no job: it is the longest an upload may wait for a worker.
3. **A key limited to this bucket**, reading and writing objects (on R2, an account API token, *Object Read & Write*),
   one per environment, apart from the key of the backups.

What it costs, and what it limits:

- **The sweep lists the whole bucket at once**, one request per 1,000 files: about 9,000 requests a month at its pace,
  under 1% of R2's free million.
- **An upload has about a minute**, retries included: past it the proxy would give up on the API first.
- **The client is `obstore`**, a binding of Rust's `object_store`: signing, retries and paging are not ours to
  maintain. `aioboto3` weighs 20 packages and lags behind the AWS client it wraps. **Accepted limit**: its calls show
  in no trace.

## The long flows as jobs

A try that dies leaves what it saved, and the next one resumes from there:
[Checkpoints](../system-design/checkpoints.md#in-museflow).

### The taste profile build

The build (#266) pays an LLM: `POST /taste-profiles` queues it, with the title, the name (the title as a slug by
default) and whether to seed it with rated tracks only. It resumes from its checkpoint, and a lease keeps two builds
off one profile ([Checkpoints](../system-design/checkpoints.md#the-taste-build-an-explicit-checkpoint-322)). The state
of the profile tells what the request does:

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

- **Only the title, the name and `rated_only`** through the API: the two bounds of the listening periods and the
  models set the cost, the owner's call, in the code and the settings.

### The playlists

Creating a playlist (#267) is the first job that writes outside our database: `POST /playlists/discovery`,
`/playlists/exploration` and `/playlists/history` each queue one, on the interactive queue. The client polls the job,
then reads the playlist by the `playlist_id` of its result. A try that dies is found again, or starts over
([Checkpoints](../system-design/checkpoints.md#the-playlist-found-again-or-started-over-326)).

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
  so that the client opens it there, or [plays it](#playback-is-a-remote-control) without leaving its screen.
- **Rating a track and skipping its rating are idempotent** (`204`), and rating clears the rating skip; another
  user's track is a `404`. Clearing the ratings of a source, as the CLI `--reset`, makes its tracks unrated and clears
  their rating skips.
  Its `source` has no default, `all` included: an empty call must not clear every rating.
- **A playlist** is rated from `GET /playlists/{playlist_id}`, whose tracks carry their score: no list repeats it.
  The blacklist after a low score goes through the blacklist routes below: the client already holds the track's
  name and primary artist.

## Playback is a remote control

```mermaid
flowchart LR
    C["Client"] -- "POST /playback/play" --> A["API"] -- "play this track" --> S["Spotify"] -- "sound" --> D["The user's<br/>active device"]
```

```
POST /playback/play?provider=spotify      {"track_id": "…", "position_ms": 0}   start a track at a position, in place of what plays
POST /playback/pause?provider=spotify                                           pause, whatever plays
GET  /playback/duration?provider=spotify&id=…                                   how long a track lasts
```

- **One command moves in a track**: the client starts it again at another position, to jump, go back or resume after a
  pause. A command sent twice by a retry gives the same result.
- **On Spotify, a seek follows the play** when the position is not 0: its Android app ignores the position of the play.
  A workaround, to remove once the app honours it (#621). **Accepted risk**: until then, such a play takes two slots of
  the rate limit and up to twice the time below, and a seek that fails answers an error though the track plays.
- **The client moves the progress bar with its own clock**: no polling, which would need one more scope. It pauses
  just before the end, as Spotify may go on with something else.
- **The duration is read from Spotify when a track starts**, by the track's ID at the provider, and not stored: the
  history export has none. A failure only hides the bar.
- **Accepted risk**: the bar is an estimate. A pause or another track started in Spotify goes unseen until the next
  command from the client.
- **No sound goes through the API**, and the provider's token never leaves it: the same routes serve the web and a
  phone, and the CLI shares their use case. They know nothing of the ratings: any screen plays a track.
- **A `409` says why nothing plays**, each with its own `code`, as the client reacts to each differently: the
  provider not connected (connect it), no active device (ask the user to start a track in the provider's app, then try
  again), Premium required or a refusal (show the link to the track), a track not linked to the provider.
- **The user waits, so it fails soon**: play and pause share the rate limit of the jobs, but take a slot only if it
  starts within 3 seconds (`SPOTIFY_INTERACTIVE_MAX_RETRY_WAIT`, a `503` otherwise), and give up after 5 seconds in
  all, retries included (`SPOTIFY_INTERACTIVE_TIMEOUT`, a `502`). The duration gives up sooner, as the album covers do.
- **The active device only**: a phone left idle for a while is no longer one, and opening the app is not enough.
  Choosing the device is left to the provider's app: listing them needs one more scope, so every user would connect
  again (dropped with #610).
- **Accepted risk**: Spotify answers a success even for a track ID that does not exist: the client then shows a track as
  playing in silence.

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
- **The provider is required**, though Spotify is the only one: a delete only takes the tracks linked to it. The client
  sends it from a select of one option, and a second provider changes no route.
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
    P["POST of a paid job<br/>taste build, discovery, exploration"] --> S["Sum the user's LLM usage<br/>since the start of each period"]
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
  WARNING log. The worker logs the cost of each try, and the owner reads the usage with `museflow llm usage`.
- **The user sees the share used beforehand** (#436): `GET /llm-budgets` gives, per capped period, the share of the
  budget spent and when it resets. A share, not an estimate such as playlists left: a job's cost varies with the
  library, and a paid plan may come to change the budgets.
- **The free jobs are not checked**: the history import and the history playlist call no LLM themselves. Nor is the CLI: the
  owner runs it.
- **The enrichment counts in the user's budget too**: it stops before a batch once the budget is spent, and
  fails no job: [Scheduled enrichment](llm-pipeline.md#scheduled-enrichment).

**A taste build checks it again before each paid step** (#333): each period and the reflection, the first included, as
a job queued under the budget may start once another one spent it. Over it, the job stops with what it paid saved and
fails with `LLMBudgetExceededError`, the name of the `429`: the client tells a spent quota from a failure, and the job
queued again gets the `Retry-After`. The build keeps its checkpoint, so that job resumes it. A playlist, a few cents,
runs to its end.

**Accepted risk: the step that crosses the budget is paid.** The spend may end above the budget by one step of a
build or one playlist, as only one job of each kind runs at a time, and by one batch of the enrichment per process of
the batch worker. Two requests at once read the same spend: the same bound holds.

**Accepted risk: an account registered again has a full budget** (#571), as its spend went with the deleted one. The
list of the emails allowed to register bounds who can, and a credit limit on the OpenRouter key the whole spend.

Each LLM step also caps the tokens of one reply (`OPENROUTER_<STEP>__MAX_TOKENS`), so that a single runaway answer
cannot cost more than a few cents: see [the LLM pipeline](llm-pipeline.md#model-choice-per-step).

## What stays out

- **Microservices**: one application, three entrypoints. The ports are where it would split.
- **A Celery result backend, SSE**: the jobs table and polling cover the need, until a web client wants the progress
  live (#401).
- **Migrations in production**: the single `initial` migration is still regenerated during development
  ([Data model](data-model.md)); a handful of family users can re-import.
