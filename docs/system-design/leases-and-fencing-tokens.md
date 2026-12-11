# Leases and fencing tokens

Only one process at a time does a piece of work, even when a process dies or freezes while holding it.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or loses the race</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "a", "name": "Process A", "color": "teal"},
    {"id": "db", "name": "Database", "sub": "the lease and the data", "color": "grey"},
    {"id": "b", "name": "Process B", "color": "indigo"}
  ],
  "steps": [
    {"from": "a", "to": "db", "text": "Takes the lease for 15 minutes, token 33"},
    {"note": "a", "style": "refused", "text": "Freezes: a slow remote call, a pause, a network cut", "detail": "It does not know that time passes"},
    {"note": "db", "text": "The lease expires"},
    {"from": "b", "to": "db", "text": "Takes the lease, token 34, and writes"},
    {"from": "a", "to": "db", "text": "Wakes up and writes with token 33", "style": "fail"},
    {"note": "db", "style": "check", "text": "Fenced: 33 is no longer the holder, the write is refused", "detail": "Without the token, A would overwrite B's work"}
  ]
}
</script>
</div>

Some work must run once at a time: two runs would pay twice, or overwrite each other. A lock held by a process seems
enough, until the process dies holding it (the work is blocked for good) or freezes and wakes up later, sure it still
holds it.

## The principle

- **A lease** is a lock with an end: its holder has the right to the work until a deadline, and must renew it to keep
  it. A dead holder blocks the work only until the deadline, then anyone may take it over.
- **One clock decides.** Processes disagree on the time; the deadline is set and compared by the store that keeps the
  lease, never by the clock of a holder.
- **A lease alone is not enough.** A holder frozen past its deadline cannot know it lost the lease: when it wakes, it
  writes as if it still held it. Checking the lease before writing does not help, as the freeze can fall between the
  check and the write.
- **A fencing token** closes that gap: each new holder gets a larger (or a new) token, sends it with every write, and
  the storage refuses a write whose token is no longer the current one. The check and the write are one atomic step,
  on the storage's side (Martin Kleppmann, *Designing Data-Intensive Applications*).
- **The length is a trade-off**: too short, a slow but healthy holder loses it in the middle of its work; too long, a
  dead holder blocks the work that long.

| Way to hold the work | What goes wrong |
|---|---|
| A transaction with `SELECT … FOR UPDATE` | The transaction stays open as long as the work: [idle in transaction](unit-of-work.md) |
| A session advisory lock | Held by a connection: it goes away with it, and a transaction-mode pooler breaks it |
| A lease alone | A frozen holder writes after it lost the lease |
| **A lease and a fencing token** | The holder renews it; a holder that lost it is refused at its next write |

## In MuseFlow

A taste profile build calls the LLM for many minutes. Two builds of one profile would pay the LLM calls twice and
overwrite each other's checkpoints. A build first claims a lease on the name, in a table of its own,
`museflow_taste_profile_build` (`UNIQUE (user_id, name)`), since the profile row only exists after the first
checkpoint (#246, [source](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/database/repositories/taste_build.py)):

- **The lease** (`lease_until`, on the database clock). The claim is one `INSERT … ON CONFLICT DO UPDATE … WHERE
  lease_until < now()`: it takes a free or expired lease, and leaves a held one untouched, so the second build stops
  before any LLM call. Each checkpoint extends it; the build releases it on exit, pause and Ctrl+C included. A build
  killed without exiting leaves an expired row, which the next build of the name takes over.
- **The fencing token** (`build_id`, drawn by each build). Every write of the build (checkpoint, final profile) first
  renews the lease *where `build_id` is still its own*, in the same transaction: a build whose lease expired and was
  taken over, e.g. stuck on a slow LLM call, finds another `build_id` and stops without writing. The renewal locks
  the lease row until the write commits, so no claim slips in between.
- **The lease knows its job.** Through the API, a dead try leaves its lease until it expires, while its message is
  redelivered at once. A claim from the same job takes that lease over, with a new fencing token, as a job runs one
  try at a time. Any other build waits for the lease to expire, and a try that was not dead stops at its next
  checkpoint ([Checkpoints](checkpoints.md#the-taste-build-an-explicit-checkpoint-322)).

No `SELECT … FOR UPDATE` or advisory lock held for the whole build: either would keep a transaction or a connection
open across the LLM calls, and a session advisory lock silently goes away with its connection (and does not survive a
transaction-mode pooler such as PgBouncer).

Its length: [LLM pipeline](../technical/llm-pipeline.md#profiler-periods-merge-reflect).

The enrichment holds its tracks with a lease on each row, its deadline as the fencing token of the release
([A work queue in the database](work-queue-in-the-database.md)).

## At a larger scale

- **A coordination service** keeps the leases when there is no single database to trust: ZooKeeper or etcd, built on
  a consensus protocol, give each lease a token that only grows (ZooKeeper's `zxid`, etcd's revision), ready to fence
  with.
- **A lock spread over several Redis nodes** (Redlock) is debated for that reason: it gives no fencing token, and its
  safety rests on the clocks of the nodes.
- **Leader election** is the same idea for a whole role: one scheduler, one relay at a time. MuseFlow runs a single
  relay instead ([Transactional outbox](transactional-outbox.md#in-museflow)).

MuseFlow needs none of them yet: the database that holds the leases is the one that stores the work, so it fences the
writes in the same transaction.
