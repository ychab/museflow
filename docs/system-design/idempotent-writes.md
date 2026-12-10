# Idempotent writes

A write that may run twice must leave the same state as if it had run once.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or loses the race</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "a", "name": "Request A", "sub": "a callback, an import", "color": "teal"},
    {"id": "db", "name": "Database", "color": "grey"},
    {"id": "b", "name": "Request B", "sub": "the same, a moment later", "color": "indigo"}
  ],
  "steps": [
    {"phase": "Read, then create"},
    {"from": "a", "to": "db", "text": "<code>SELECT</code>: no row"},
    {"from": "b", "to": "db", "text": "<code>SELECT</code>: no row either"},
    {"from": "a", "to": "db", "text": "<code>INSERT</code>"},
    {"from": "b", "to": "db", "text": "<code>INSERT</code>: a duplicate, or a unique violation", "style": "fail"},
    {"phase": "One statement, decided by a unique key"},
    {"from": "a", "to": "db", "text": "<code>INSERT … ON CONFLICT (key) DO …</code>"},
    {"from": "b", "to": "db", "text": "The same statement: it meets A's row and follows the conflict rule"},
    {"note": "db", "style": "done", "text": "One row, whatever the order"}
  ]
}
</script>
</div>

A write runs twice more often than it seems: a user sends the same file again, a client retries after a timeout that
hid a success, a message is delivered twice, two requests race. Without care, each replay adds a row, counts a play
twice or fails on a constraint.

## The principle

An operation is **idempotent** when running it again changes nothing: `f(f(x)) = f(x)`. A write becomes idempotent
when what it writes carries an identity the database can check:

- **A natural key and a unique constraint.** The key is what makes two rows the same thing (a user and a fingerprint,
  a track and a play time), and the constraint makes the database, not the code, refuse the second one.
- **An upsert** (`INSERT … ON CONFLICT` in PostgreSQL, `MERGE` in the SQL standard): one statement that inserts, or
  applies a rule to the row already there. It closes the race of *read, then create* (a **check-then-act** race),
  which no isolation level short of `SERIALIZABLE` prevents.
- **The conflict rule says what a replay means**: `DO NOTHING` keeps the first write; `DO UPDATE` refreshes the row,
  column by column (keep, overwrite, merge).
- **Not every upsert is idempotent.** `SET total = total + excluded.total` adds again on each replay: right when each
  run really happened, wrong when it is the same run sent twice.
- **Without a natural key**, the client draws one, an **idempotency key**, and the server keeps the answers by key.

## In MuseFlow

A write that may run twice is one statement against a unique key, not a read then a create. Each conflict rule
protects something:

| Write | Unique key | On conflict | Why |
|---|---|---|---|
| Plays of an import | `(track_id, played_at)` | nothing | The same files sent again add no play |
| Tracks of an import | `(user_id, fingerprint)` | merge, column by column (below) | A re-import refreshes the import's data, never the user's |
| LLM usage, `llm import` (#245) | `(user_id, run_id, step, model)` | nothing | Two imports of one file at once count it once |
| LLM usage, a batch's cost | `(user_id, run_id, step, model)` | **add** | Each batch was paid: summing is the point, so it is saved once, with its batch ([Cost tracking](../technical/llm-pipeline.md#cost-tracking)) |
| Provider token, OAuth callback (#244) | `(user_id, provider)` | overwrite | Two callbacks at once leave one token, the latest |
| A job (#261) | `(user_id, kind)`, only while pending or running: a *partial* unique index | refused, `409` | A second click queues nothing: two taste builds would pay twice ([Splitting the API from long work](api-and-long-work.md#the-jobs-table-298)) |

One exception, an accepted risk: `playlist import` reads the playlists already there, then creates the others, with no
unique key on their provider ID. Importing twice adds nothing, but two imports at once could duplicate a playlist: only
the owner runs them, from the CLI.

The tracks' merge rules (`TrackRepository.bulk_upsert`,
[source](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/database/repositories/track.py)):

| Column | On conflict |
|---|---|
| `source` | bitwise OR, so a track found in history and later suggested keeps both flags |
| `score` | keep existing unless null (`COALESCE`), a re-import never overwrites a rating |
| `provider_links` | JSONB concatenation |
| `name`, `artists`, `album_name` | overwritten by the import |
| `score_skipped`, `genres`, `moods`, `locales` | **never updated**, so user decisions and enrichment survive a re-import |

The last row is a deliberate asymmetry: derived data from the import may be refreshed, human or LLM-added data may not.
The restore path for ratings and enrichment is the `rate` and `enrich` export / import commands, not the importer.

An upsert also tells whether it created the row: `RETURNING (xmax = 0)`, true for a row this statement inserted, as
PostgreSQL leaves `xmax` empty on a fresh row. The import report counts the new tracks that way, with no second
query.

## At a larger scale

- **Idempotency keys on the API**: a client that retries a payment or an order sends an `Idempotency-Key` header, and
  the server answers a replay with the stored response. MuseFlow's jobs get most of it from the partial index above,
  which refuses a second job of a kind while the first is active.
- **A deduplication table** for messages: a consumer records the id of each message it handled, in the transaction of
  its writes. *Exactly once* is in practice **at-least-once delivery plus an idempotent consumer**.
- **Upserts across shards** need the unique key to include the shard key, or the database can no longer enforce it.

MuseFlow needs none of them yet: one database enforces every key.
