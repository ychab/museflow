# A work queue in the database: SKIP LOCKED

Several runs share one table of work, and no row is done twice: each run claims the rows no other run holds.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or loses the race</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "a", "name": "Run A", "color": "teal"},
    {"id": "db", "name": "Database", "sub": "tracks without tags", "color": "grey"},
    {"id": "b", "name": "Run B", "color": "indigo"}
  ],
  "steps": [
    {"phase": "No claim"},
    {"from": "a", "to": "db", "text": "Reads the 50 tracks most worth enriching"},
    {"from": "b", "to": "db", "text": "Reads the same 50 tracks"},
    {"note": "a", "text": "Pays the LLM for them"},
    {"note": "b", "style": "refused", "text": "Pays the LLM for them too", "detail": "Each run is right on its own: the rows were free when it read them"},
    {"phase": "A claim per run"},
    {"from": "a", "to": "db", "text": "Claims the 50 tracks: locked, then held"},
    {"from": "b", "to": "db", "text": "Claims the same tracks: leaves them out, its batch shrinks", "style": "fail"},
    {"note": "db", "style": "check", "text": "Each track is paid once", "detail": "B neither waits for A nor pays A's tracks"}
  ]
}
</script>
</div>

A table holds work to do: rows in a state that says so (tracks without tags, jobs pending). Several processes take
from it at once, to share the load or because a schedule starts a run while the last one still goes on. Reading the
rows is not taking them: two readers see the same free rows, and both do the work. When the work is a paid call, it
is paid twice.

## The principle

- **`SELECT … FOR UPDATE SKIP LOCKED`** turns a table into a queue. `FOR UPDATE` locks the rows it returns;
  `SKIP LOCKED` leaves out those another transaction has locked, instead of waiting for it. Each taker gets rows no
  other one is taking, in one statement.
- **The lock ends with the transaction.** A row lock that lasts the whole work keeps a transaction open across it:
  never across a remote call ([Short transactions](unit-of-work.md)). The claim writes a **lease on the row** in the
  same statement, a deadline until which the row is held, then commits: the lock is gone, the hold stays.
- **Checked again under the lock.** The rows to claim were chosen earlier, without a lock. Under `READ COMMITTED`,
  PostgreSQL's default, a row locked by `FOR UPDATE` is read again in its latest version, and its `WHERE` checked
  again: a row another taker finished since the choice leaves the batch.
- **One lock order.** Two transactions that lock the same rows in opposite orders wait for each other, a
  **deadlock** PostgreSQL ends by failing one. Every write locks the rows in one order: the second one waits, or skips.
- **The lease's deadline is its fencing token.** A taker frozen past its deadline may find its rows claimed by
  another: it frees only the rows that still hold its own deadline ([Leases and fencing tokens](leases-and-fencing-tokens.md)).

| Way to take the rows | What goes wrong |
|---|---|
| Read, then work | Two takers do the same rows |
| `SELECT … FOR UPDATE` for the whole work | The second taker waits, then does them again; the transaction stays open across the work |
| `SKIP LOCKED` alone, committed | The lock goes with the commit: the next taker finds the rows free |
| A lease alone, read then written | Two takers read the same free rows, and both write their lease |
| **`SKIP LOCKED` and a lease, in one statement** | The lock settles the race, the lease holds the rows through the work |

## In MuseFlow

```mermaid
flowchart TB
    R["Rank the tracks without tags,<br/>no lock"] --> C["Claim a batch:<br/>FOR UPDATE SKIP LOCKED,<br/>in fingerprint order"]
    C --> K{"Still free and<br/>still missing tags?"}
    K -- no --> X["Skipped: another run's"]
    K -- yes --> H["Held: enrich_retry_at,<br/>then commit"]
    H --> L["LLM call,<br/>no transaction"]
    L --> W["Write the tags and release<br/>where the hold is still its own"]
```

The enrichment pays the LLM for the catalog's tracks without tags, and two runs may meet: beat starts one while the
last one goes on, a user brings tracks in (#567), or an admin runs `enrich tracks` (#475,
[LLM pipeline](../technical/llm-pipeline.md#scheduled-enrichment)). The work queue is the catalog itself:
`museflow_track`, its missing tags, and one column, `enrich_retry_at`, the lease ([source](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/database/repositories/track.py)):

- **`rank_for_enrichment`** chooses the tracks, most worth paying for first, in a short transaction with no lock: a
  ranking over every listener is too long to hold locks.
- **`claim_for_enrichment`**, before each batch, locks its tracks with `SKIP LOCKED`, keeps those still free and
  still missing a tag, and sets their `enrich_retry_at`, in one `UPDATE`. A track another run holds or enriched since
  the ranking leaves the batch: that run paid for it.
- **`release_for_enrichment`**, once the tags are written, clears `enrich_retry_at` in the same transaction, only where
  it still holds the batch's own deadline.
- **The fingerprint orders every lock** on the catalog, the claim, the release and the import's upserts alike
  ([Idempotent writes](idempotent-writes.md#in-museflow)).

The lease is a day long, far beyond a batch: a track whose LLM answer was unusable is not paid again at each run.

### Failures

| Failure | What catches it |
|---|---|
| The LLM is down, or rate limits | The batch is released at once: the next run tries it again |
| An unusable answer, or a track left out | The tracks stay held a day, then any run may take them |
| The process dies with a batch held | The lease expires: the batch is paid again, once at most |
| A run frozen past its lease | Another run may claim its tracks. The late one still writes its tags, the same ones, but frees only the tracks that hold its own deadline: none |

The tag write itself has no fencing token: a late answer is already paid, and writing it changes nothing
([Idempotent writes](idempotent-writes.md#in-museflow)).

### Why not a message queue

MuseFlow has one, RabbitMQ, for the jobs users start ([Message queues](message-queues.md)). The enrichment does not
use it for its tracks:

- **The state is already in the row.** A track's missing tags say it needs work; a message per track would copy that
  state, and keeping both in step would need the [transactional outbox](transactional-outbox.md).
- **The order changes at each run.** The ranking follows the plays: messages queued yesterday would come in
  yesterday's order.
- **Nothing to deliver.** A run finds its work in the catalog: one message starts it, from beat or from a job, never one
  per track.

## At a larger scale

- **Parallel batches** in one run, or several workers, take from the same table with the same claim (#441).
- **The ranking** reads every play of every listener at each run; with many users it would read play counts kept up
  to date at import (#483).
- **A real queue wins** when the producers and the consumers are different services, when the work must reach
  several consumers, or when the rate of claims makes the table a hot spot. PostgreSQL-based queues (pgmq, the job
  tables of Oban or Solid Queue) push `SKIP LOCKED` far before that.

MuseFlow needs none of them yet: one table, a lease per row, and a handful of runs.
