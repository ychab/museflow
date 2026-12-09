# Checkpoints and resumable work

A long piece of work saves how far it went, so that a new try picks up there instead of starting over.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or is paid twice</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "worker", "name": "Worker", "sub": "a long job, in batches", "color": "teal"},
    {"id": "db", "name": "Database", "color": "grey"},
    {"id": "svc", "name": "Paid service", "sub": "billed per call", "color": "amber"}
  ],
  "steps": [
    {"phase": "No checkpoint"},
    {"from": "worker", "to": "svc", "text": "Batches 1 to 3, paid"},
    {"note": "worker", "style": "refused", "text": "Killed during batch 4", "detail": "A redeploy, out of memory, a lost connection"},
    {"from": "worker", "to": "svc", "text": "Try 2: batches 1 to 3 again, paid twice", "style": "fail"},
    {"phase": "A checkpoint per batch"},
    {"from": "worker", "to": "svc", "text": "Batch 1, paid"},
    {"from": "worker", "to": "db", "text": "Commits the batch's result and the progress, in one transaction", "detail": "Batches 2 and 3 alike"},
    {"note": "worker", "style": "refused", "text": "Killed during batch 4"},
    {"from": "worker", "to": "db", "text": "Try 2: reads where try 1 stopped"},
    {"from": "worker", "to": "svc", "text": "Batch 4 and the rest"},
    {"note": "db", "style": "done", "text": "Only the batch in flight may be paid twice"}
  ]
}
</script>
</div>

A job of many minutes dies sooner or later: a redeploy, a process out of memory, a lost connection, a provider down
for a while. Started over, it pays again for everything it had done, and a job that always dies before its end never
ends.

## The principle

- **A checkpoint** records how far the work went; a new try, the **resume**, skips what is done.
- **The progress commits with the result**, in one transaction: a result saved without its progress is done again,
  a progress saved without its result is lost.
- **The data can be the checkpoint.** When what is left is a query (the rows still missing a field), nothing records
  the progress, so nothing can drift from the data.
- **The step in flight runs again**: a resume is *at least once* at the grain of a step, so each step's write is
  [idempotent](idempotent-writes.md).
- **A resume reads the inputs of the first try.** Computed again, they may have changed in between, and the result
  would mix two inputs.
- **The grain is a trade-off**: small steps lose less when a try dies, and write more often.
- **A side effect outside the database** (a call that creates something remotely) can't commit with the
  checkpoint: it needs an idempotency key the remote side honours, an intent recorded before the call and settled
  after, or an accepted risk.

| Way to resume | A new try | Fits |
|---|---|---|
| Start over | Does everything again | Cheap work, idempotent |
| The data as checkpoint | Queries what is left | Independent items, each done or not |
| An explicit checkpoint | Reads the saved state and its position | A computation folding into one state |
| An intent record | Settles what the dead try started | A side effect outside the database |

## In MuseFlow

```mermaid
flowchart TB
    D["A try dies"] --> K{"The job"}
    K -- "history import" --> S1["Starts over:<br/>the plays saved are skipped"]
    K -- "enrichment" --> S2["Asks for the tracks<br/>still missing a field"]
    K -- "taste build" --> S3["Reads its checkpoint:<br/>the profile, the period, the cut"]
    K -- "playlist" --> S4["Finds the playlist of its job,<br/>or starts over"]
```

Every flow commits a block per step ([Short transactions](unit-of-work.md)): what a try saved survives its death. The
CLI and the worker run the same use cases; a job's next try resumes on its own
([Message queues](message-queues.md#a-message-for-a-job-already-running-298)), the CLI with the same command again.

### The history import starts over (#303)

Free work, so no checkpoint: a try that died reads the files again, and saves the tracks and their plays a chunk at
a time, one block per chunk
([source](https://github.com/ychab/museflow/blob/main/museflow/application/use_cases/track_history_import.py)). A
play already saved is skipped, by its unique key ([Idempotent writes](idempotent-writes.md#in-museflow)), so a
second run adds none.

### The enrichment: the data is the checkpoint (#314)

The enrichment runs batch by batch, each batch saved in a transaction of its own, with its cost
([source](https://github.com/ychab/museflow/blob/main/museflow/application/use_cases/track_enrich.py)). A try that
dies leaves those batches saved.

A track enriched has its fields, a track left has none: a try that resumes asks for the tracks still missing a
field, and pays only for them. Nothing records how far a try went.

```mermaid
flowchart LR
    T1["Try 1<br/>batches 1 to 3 saved"] --> K["Killed<br/>mid-batch 4"]:::fail
    K --> T2["Try 2, resumed<br/>the tracks still missing a field"]
    T2 --> B["Batch 4 and the rest:<br/>paid once"]:::ok
    T2 -. "batches 1 to 3:<br/>no longer missing" .-> S["Not sent again"]:::ok

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

- **What breaks it**: `force` and `limit`, which the API leaves out. With `force`, a try that resumes can't tell the
  tracks done again from the others and pays the whole library once more; with `limit`, it counts its cap from the
  tracks left and goes past it.

| What fails | What happens | Paid again |
|---|---|---|
| OpenRouter answers `5xx`, or times out | The adapter retries the call ([Retries](retries.md)) | Nothing: a failed call is not billed |
| An invalid reply | Asked again (`@self_heal`), then the batch fails; 3 in a row stop the job | The replies asked again |
| OpenRouter down, a rate limit longer than the client waits | The job fails (`TrackEnrichmentAbortedError`): queue another one, it resumes | Nothing |
| The OpenRouter key's credits spent (its cap, the balance, a guardrail budget) | The job fails alike, and an `ERROR` log tells the operator to top the key up: every user's paid jobs fail until then | Nothing |
| The database, while a batch is saved | A transient error: the task is retried, and resumes | That one batch: accepted risk |
| The worker or its process, killed | Redelivered or retried: the job resumes | The batch in flight |
| The configured model, gone from OpenRouter or missing a parameter | The job fails (`LLMModelError`) before any batch. Queuing another one fails alike: the operator fixes the setting | Nothing |
| The user's [budget](../api-and-workers.md#a-paid-job-is-capped-by-the-users-budget), spent before a batch | The job fails (`LLMBudgetExceededError`), no automatic retry: a job queued after the period resumes | Nothing |

### The taste build: an explicit checkpoint (#322)

A build folds its listening periods, one by one, into a single profile: what is left is no query, so the build saves
a checkpoint, on the profile's own row
([source](https://github.com/ychab/museflow/blob/main/museflow/application/use_cases/taste_profile_build.py)). After
every period, one block saves the partial profile, `status = BUILDING`, the index of the period
(`checkpoint_batch_index`) and its cost; the first one also saves the periods cut (`checkpoint_periods`). On
completion the row becomes `FINISHED` and the checkpoint columns are cleared.

- **Pause, then resume.** A rate limit over the wait, or a reply still invalid after `@self_heal`, raises
  `TasteProfileBuildPausedError` instead of losing the run; `taste build --resume` continues from the next period.
  `TASTE_PROFILE_BUILD_THROTTLING_SLEEP_SECONDS` can space out periods to stay under a quota.
- **The worker always resumes**: a try picks up after the last period saved, whether a pause, a dead worker or a
  transient error stopped the one before. A paused build fails its job with `TasteProfileBuildPausedError`: the same
  request queues the job that resumes it.
- **A resume reads its first cut back** (#324). It reads the periods saved instead of cutting the history again,
  which an import, a rating or a delete since would cut otherwise, mixing two cuts in one profile. What changed is
  left for the next build. The cut holds one `rated_only`: a request asking for the other is refused, at the POST
  and again by the build.
- **The reflection is resumable too.** Its result is not checkpointed, but the merged profile is saved after the last
  period: a failure of that final call (reported as batch N/N) pauses the build, and the resume repeats only that
  call.
- **A finished profile is never built again by a resume**: a try killed after saving it, before its job was done,
  finds it finished and returns it, paying nothing.
- **One build at a time**: two builds would overwrite each other's checkpoints, so a build holds a lease, which the
  next try of the same job takes over ([Leases and fencing tokens](leases-and-fencing-tokens.md#in-museflow)).

| What fails | What happens | Paid again |
|---|---|---|
| A rate limit, an invalid reply after `@self_heal` | The job fails (`TasteProfileBuildPausedError`): the same request resumes it | Nothing |
| The user's [budget](../api-and-workers.md#a-paid-job-is-capped-by-the-users-budget), spent before a period or the reflection | The job fails (`LLMBudgetExceededError`): the same request resumes it, once the period is over | Nothing |
| The database, while a period is saved | A transient error: the task is retried, takes its lease back, resumes | That one period: accepted risk |
| The worker or its process, killed | Redelivered or retried: the job takes its lease back, resumes | The period in flight, or the reflection |
| Killed after the profile was saved | The next try returns the profile: the job is done | Nothing |
| A try still alive after its job moved on | Its next checkpoint finds the lease taken over: it stops | One period at most |

### The playlist: found again, or started over (#326)

A playlist is created on the provider, a side effect outside the database, then saved with its job's ID:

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

## At a larger scale

- **Durable execution** (Temporal, AWS Step Functions): the engine records the result of every step in an event
  history, and a new worker replays it to resume, the code written as if nothing ever failed.
- **Distributed snapshots** (Apache Flink, after the Chandy-Lamport algorithm): a stream processor checkpoints the
  state of every operator at one consistent cut, and restarts them all from the last one.
- **Consumer offsets** (Kafka): a consumer commits how far it read, at best in the transaction of its own writes,
  the same rule as the progress with its result.

MuseFlow needs none of them yet: one try runs a job at a time, and the database that stores the work keeps its
progress in the same transaction.
