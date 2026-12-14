# Message queues: at-least-once, idempotent workers, backpressure

A broker hands each message to one worker, and hands it again until the work is done: so the work must bear running
twice.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or is refused</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "a", "name": "Worker A", "color": "teal"},
    {"id": "mq", "name": "Broker", "sub": "the queue", "color": "amber"},
    {"id": "b", "name": "Worker B", "color": "indigo"}
  ],
  "steps": [
    {"phase": "Acknowledged on delivery: at most once"},
    {"from": "mq", "to": "a", "text": "Delivers the message"},
    {"from": "a", "to": "mq", "text": "Acknowledges it at once"},
    {"note": "a", "style": "refused", "text": "Dies mid-task"},
    {"note": "mq", "style": "refused", "text": "Acknowledged: nothing comes back, the work is lost"},
    {"phase": "Acknowledged at the end: at least once"},
    {"from": "mq", "to": "a", "text": "Delivers the message"},
    {"note": "a", "style": "refused", "text": "Dies mid-task, nothing acknowledged"},
    {"from": "mq", "to": "b", "text": "Delivers it again, marked redelivered"},
    {"note": "b", "style": "check", "text": "Runs the task a second time", "detail": "The half A did too: safe only if the task is idempotent"},
    {"from": "b", "to": "mq", "text": "Acknowledges it at the end"},
    {"note": "mq", "style": "done", "text": "The work is done, part of it maybe twice"}
  ]
}
</script>
</div>

A queue lets the API hand work over and answer, and lets workers take it at their pace. But a worker dies holding a
message: when the broker considers the message handled decides whether the work is lost, or run twice. And a
worker that takes more messages than it can run holds them away from the others.

## The principle

- **Competing consumers**: a pool of workers reads one queue, and each message goes to one of them.
- **The acknowledgement sets the guarantee**:

| Guarantee | Acknowledged | A worker dies mid-task |
|---|---|---|
| At most once | On delivery | The message is lost |
| **At least once** | Once the work is done | The message comes back: the work may run twice |
| Exactly once | | No broker promises it end to end: *at least once* plus an [idempotent](idempotent-writes.md) consumer gives its effect |

- **An idempotent consumer**: a duplicate, redelivered or published twice, leaves the state as one run would. A
  conditional start, a deduplication key, a [resume](checkpoints.md) from what the first run saved.
- **A poison message** fails at every try: after a few, it goes to a **dead-letter queue**, apart, for an operator,
  instead of looping.
- **Backpressure**: a worker takes only what it can run. The **prefetch** caps the messages a worker holds delivered
  but not acknowledged: high, a slow task keeps messages that idle workers could run; at 1, each message goes to a
  free worker.
- **A worker that hangs** holds its message for good: a **consumer timeout** (a *visibility timeout* in Amazon SQS)
  gives it back. It must outlast the longest task, or a healthy task runs twice.

## In MuseFlow

RabbitMQ and Celery, since #296 ([`worker/main.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/entrypoints/worker/main.py),
[`worker/const.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/entrypoints/worker/const.py)).
The relay publishes the jobs ([Transactional outbox](transactional-outbox.md#in-museflow)), the
workers run them. Each failure has what catches it:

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

### Delivery (#296)

- **At least once.** A message is acknowledged once its task is over (`acks_late`): a worker that dies leaves it to
  another. A task whose broker connection drops is cancelled (#442), as its message, unacknowledged, comes back to
  another worker. A task may then run twice, so **every task is idempotent**: it starts its job by a
  compare-and-swap, and the use cases resume from their [checkpoints](checkpoints.md).
- **One message at a time per process** (prefetch 1): a long task never holds others back in its prefetch, so a
  free process takes the next message. A worker runs `WORKER_CONCURRENCY` processes (2 by default).
- **A process lost mid-task is retried**, like a transient error and up to the same limit
  ([Retries](retries.md#in-museflow)), then dead-lettered: a requeue instead would run a task that kills its process
  every time again, up to the delivery limit of the queue.
- **Unexpected failures go to a dead-letter queue**, `museflow.dead_letter`, read with `make broker-dead-letters`: a
  failed task is rejected without a requeue, and RabbitMQ moves it there. Only what needs an operator lands there:
  an [expected failure](retries.md#in-museflow) ends the task normally.
- **A consumer timeout per queue** catches a worker that hangs: 2 hours for the batch queue, 15 minutes for the
  interactive one. An enrichment run from the CLI, 51 LLM calls in a row, took 35 minutes: 2 hours leave room for a
  longer job and its retries. A scheduled enrichment starts no batch after an hour. Both are quorum queues, on one
  node: since RabbitMQ 4.3, a classic queue refuses the timeout.

### A message for a job already running (#298)

A worker starts its job by a [compare-and-swap](compare-and-swap.md),
`UPDATE … SET status = 'running' WHERE status = 'pending'`: of two workers, only one wins. But a `running` job may be alive, or left by a worker that died. The message tells:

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
        {"phase": "The relay publishes twice: it died before marking the job published"},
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

## At a larger scale

- **A log instead of a queue** (Kafka): the messages are kept and read by offset, in order within a partition, by
  key; a consumer group shares out the partitions.
- **Scaling on the lag**: workers added while messages wait, removed when the queue is empty.
- **A replicated broker**: quorum queues spread over several nodes, replicated by Raft, survive the loss of one.
- **Pushing back on producers**: a queue length limit refuses new messages, which the producer turns into a `429`
  or a `503` for its own clients.

MuseFlow needs none of them yet: one broker serves a few jobs an hour, and the jobs table already refuses a second
job of a kind.
