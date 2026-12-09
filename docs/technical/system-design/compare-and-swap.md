# Compare-and-swap

Write a row only if it still holds what was read: the other writer's change is never silently lost.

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
    {"id": "db", "name": "Database", "sub": "a row: v1", "color": "grey"},
    {"id": "b", "name": "Process B", "color": "indigo"}
  ],
  "steps": [
    {"phase": "Read, modify, write"},
    {"from": "a", "to": "db", "text": "Reads v1"},
    {"from": "b", "to": "db", "text": "Reads v1"},
    {"from": "a", "to": "db", "text": "Writes v2, computed from v1"},
    {"from": "b", "to": "db", "text": "Writes v3, computed from v1: A's v2 is lost", "style": "fail"},
    {"phase": "Compare-and-swap"},
    {"from": "a", "to": "db", "text": "<code>UPDATE … SET v2 WHERE value = v1</code>: 1 row"},
    {"from": "b", "to": "db", "text": "<code>UPDATE … SET v3 WHERE value = v1</code>: 0 rows", "style": "fail"},
    {"note": "b", "style": "check", "text": "Knows it lost: reads v2, then decides", "detail": "Retry from v2, take v2 as it is, or give up"}
  ]
}
</script>
</div>

Two processes read the same row, each computes a new value from what it read, and both write: the second write
erases the first without knowing it existed. It is the **lost update**, the classic **read-modify-write** race. Nothing
fails, which is what makes it dangerous: a token refreshed twice, one refresh token kept that the provider already
replaced, a counter one short.

## The principle

**Compare-and-swap** (CAS, or compare-and-set) makes the write conditional on the state it was computed from: *set
the new value if the current one is still the one I read*. Its answer, 1 row or 0, says whether this writer won. It
is **optimistic concurrency control**: no lock is held while computing, and a conflict is detected at the write,
then handled by the loser.

| Approach | How | Cost |
|---|---|---|
| **Optimistic**: compare-and-swap | `UPDATE … WHERE value = :read` or `WHERE version = :read`, a version column | The loser must decide: retry, reread, give up |
| **Pessimistic**: lock first | `SELECT … FOR UPDATE`, then the write, in one transaction | The lock lasts as long as the transaction: never across a remote call |
| **Isolation**: let the database detect it | `SERIALIZABLE`, or `REPEATABLE READ` on one row | Every transaction may fail to serialize and must be retried |

- **The comparison and the write are one statement.** A `SELECT` then an `UPDATE` reopens the race between them.
- **The compared value must change at each write.** A version number does; a value that can come back (A, B, then A
  again) lets a stale writer win, the **ABA problem**.
- **Under `READ COMMITTED`**, PostgreSQL's default, an `UPDATE` waiting for a row lock checks its `WHERE` again on the
  latest version of the row once it holds the lock. A concurrent write can't slip in between the comparison and the
  write.

## In MuseFlow

`READ COMMITTED` is kept. It does not stop a read-then-write race, so no such race is left to it: each write that
depends on a state holds in one statement, settled by a unique constraint ([Idempotent writes](idempotent-writes.md))
or by a condition on the row it writes. `SERIALIZABLE` would catch such races too, at the cost of retrying every
transaction that fails to serialize (#243).

### The Spotify token refresh (#244)

Two processes of one user (a CLI command and a job, two jobs) may find the access token expired at once. Each
refreshes it at Spotify, outside any transaction, then saves the new token only if the row still holds the access
token it read ([source](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/providers/spotify/session.py)).
The loser reads the row and takes over the winner's token. The stored tokens are encrypted, so the comparison
needs a deterministic cipher ([Token encryption](../token-encryption.md#refresh-a-deterministic-cipher)).

??? example "The refresh, step by step"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "session", "name": "Spotify session", "sub": "_refresh_token_safely", "color": "teal"},
        {"id": "repo", "name": "Repository", "sub": "OAuthProviderTokenSQLRepository", "color": "indigo"},
        {"id": "cipher", "name": "Cipher", "sub": "TokenCipherPort (AES-SIV)", "color": "amber"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_provider_auth_token", "color": "grey"},
        {"id": "spotify", "name": "Spotify", "sub": "accounts.spotify.com", "color": "green"}
      ],
      "steps": [
        {"phase": "Refresh, outside any transaction"},
        {"note": "session", "text": "The access token expired", "detail": "<code>stale_token</code> in memory, in clear"},
        {"from": "session", "to": "spotify", "text": "POST /api/token (refresh_token)"},
        {"from": "spotify", "to": "session", "text": "A new access token (sometimes a new refresh token)"},
        {"phase": "Compare-and-swap, one short transaction"},
        {"from": "session", "to": "repo", "text": "<code>update(token_in, expected_token_access=stale.access)</code>", "detail": "The port's signature is unchanged"},
        {"from": "repo", "to": "cipher", "text": "Encrypts the new values with the current key, the expected one with <strong>each</strong> key"},
        {"note": "cipher", "style": "check", "text": "Deterministic: same token, context and key give the same bytes", "detail": "One of them equals the stored bytes as long as nobody replaced them, whichever key wrote them"},
        {"from": "repo", "to": "db", "text": "<code>UPDATE … WHERE token_access IN (:expected_per_key) RETURNING …</code>"},
        {"note": "db", "style": "check", "text": "Locks the row, checks the condition again on its latest version", "detail": "A concurrent write can't slip in between the comparison and the write"},
        {"from": "db", "to": "repo", "text": "1 row: this refresh wins"},
        {"from": "db", "to": "repo", "text": "0 rows: another session replaced the token meanwhile", "style": "fail", "detail": "The session reads the row and takes over the newer token; deleted meanwhile, it saves its own with an upsert"},
        {"phase": "Spotify rejects the refresh token (invalid_grant)"},
        {"from": "session", "to": "repo", "text": "<code>delete(expected_token_refresh=stale.refresh)</code>"},
        {"from": "repo", "to": "db", "text": "<code>DELETE … WHERE token_refresh IN (:expected_per_key)</code>", "detail": "Same principle: the expected refresh token is encrypted with each key, then compared as bytes"},
        {"note": "session", "style": "done", "text": "The guarantee of #244 holds", "detail": "Same statements, same conditions, no lock held during the call to Spotify"}
      ]
    }
    </script>
    </div>

### The other compare-and-swaps

- **The API refresh token** swaps the stored hash only where it is still the hash of the token sent: of two refreshes
  with one token, one wins, and the second reveals a copy ([API authentication](../api-authentication.md#refresh-each-token-used-once)).
- **A worker starts its job** with `UPDATE … SET status = 'running' WHERE status = 'pending'`: of two workers, one
  wins ([API and workers](../api-and-workers.md#a-message-for-a-job-already-running)).
- **The taste build lease** is taken and renewed by a condition on its row ([Leases and fencing tokens](leases-and-fencing-tokens.md)).

## At a larger scale

- **Over HTTP**: an `ETag` on each resource and `If-Match` on the write, `412 Precondition Failed` to the loser. It
  carries CAS to a client that edits a document for minutes, where no lock could last.
- **Key-value stores and caches** offer it as one call: a `CAS` token in Memcached, a conditional write in DynamoDB,
  `WATCH` then `MULTI` in Redis.
- **Hot rows**: with many writers on one row, most lose and retry. CAS then gives way to a queue in front of the row,
  or to a design that splits it (a counter sharded in several rows).

MuseFlow needs none of them yet: its conflicts are rare and between few processes, and no client edits a resource
for long.
