# Transactional outbox

A database and a broker share no transaction: write the message in the database, in the same commit as the data, and
a relay sends it.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or is refused</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "svc", "name": "Service", "color": "teal"},
    {"id": "db", "name": "Database", "color": "indigo"},
    {"id": "mq", "name": "Broker", "color": "amber"}
  ],
  "steps": [
    {"phase": "Commit, then publish"},
    {"from": "svc", "to": "db", "text": "Commits the order"},
    {"note": "svc", "style": "refused", "text": "Crashes before the publish"},
    {"note": "mq", "style": "refused", "text": "No message: the order waits for good, no one told"},
    {"phase": "Publish, then commit"},
    {"from": "svc", "to": "mq", "text": "Publishes the message"},
    {"from": "svc", "to": "db", "text": "The commit fails: rolled back", "style": "fail"},
    {"note": "mq", "style": "refused", "text": "A message for an order that doesn't exist"},
    {"phase": "The outbox"},
    {"from": "svc", "to": "db", "text": "Commits the order and its message, one transaction"},
    {"from": "db", "to": "mq", "text": "A relay reads the message, publishes it, marks it sent"},
    {"note": "mq", "style": "done", "text": "No order without its message, no message without its order"}
  ]
}
</script>
</div>

A service often changes its data and tells another process about it: save a job and queue its task, save an order
and announce it. These are two writes to two systems, and no transaction spans them. Whatever the order, a crash
between them leaves one without the other: data no one acts on, or a message about data that was never saved.

## The principle

- **The dual write problem**: two systems, two writes, no atomicity. A two-phase commit across them would need the
  broker to take part, and most don't.
- **The transactional outbox**: the message is a row, written in the same transaction as the data. The commit saves
  both or neither.
- **A message relay** reads the outbox, publishes each message, then marks it sent. A crash between the publish and
  the mark publishes it again: the relay delivers **at least once**, so the consumer must be
  [idempotent](idempotent-writes.md).
- **How the relay learns of a message**:

| Relay | How it finds the messages | The cost |
|---|---|---|
| A **polling publisher** | Reads the outbox every few seconds | A query per round, and up to a round of delay |
| A notification, then a poll | Woken on commit (`LISTEN/NOTIFY` in PostgreSQL); the poll catches a notification missed | Two paths to maintain, no delay |
| **Log tailing**: change data capture | Reads the database's write-ahead log (Debezium) | A service of its own, and access to the log |

- **Order**: one relay reading the oldest first publishes in the order the messages were written, as far as their
  commits have made them visible; several relays keep an order only per key.

## In MuseFlow

The API commits the job and never talks to RabbitMQ: **the jobs table is the outbox** (#261), and no table of its own.
A job's empty `published_at` is its unsent message; the relay, a process of its own, publishes those jobs, then sets
it ([`worker/relay.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/entrypoints/worker/relay.py),
[`job_publish.py`](https://github.com/ychab/museflow/blob/main/museflow/application/use_cases/job_publish.py), #298).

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

- **Woken by `LISTEN/NOTIFY`**: the API sends a `pg_notify` in the job's transaction, delivered on commit only. A
  5-second poll catches a notification missed while the relay restarted.
- **The oldest first**, through a partial index of the jobs not yet published
  ([`models/job.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/database/models/job.py)).
- **Publishes out of any transaction**, each message confirmed by RabbitMQ. The round stops at the first publish
  refused, which waits for the next round.
- **Under the trace of the request**, saved with the job: the outbox would break it otherwise
  ([Distributed tracing](distributed-tracing.md#in-museflow)).
- **A single relay** (the `relay` service, `make run-relay`): two would publish the same jobs. Several would need a
  [lease](leases-and-fencing-tokens.md).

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
        {"phase": "3. The relay dies between the publish and its mark"},
        {"from": "relay", "to": "mq", "text": "Message published and confirmed"},
        {"note": "relay", "text": "Crashes before <code>published_at</code>", "style": "refused"},
        {"from": "relay", "to": "mq", "text": "Restarted, it publishes again: the job has two messages", "detail": "At least once"},
        {"from": "worker", "to": "db", "text": "Message 1 starts the job; message 2 finds it running, and is dropped", "detail": "<a href=\"../message-queues/#a-message-for-a-job-already-running-298\">A message for a job already running</a>"}
      ]
    }
    </script>
    </div>

## At a larger scale

- **Change data capture** instead of the relay's queries: Debezium reads the write-ahead log and feeds Kafka, with
  no poll and no index to keep.
- **An outbox table of its own**, when the messages outlive or outnumber the rows they come from: rows deleted once
  sent, so the table stays small.
- **Several relays**, each holding a lease, or each a partition of the outbox, keeping the order per key.

MuseFlow needs none of them yet: a few jobs an hour, one relay woken at each commit.
