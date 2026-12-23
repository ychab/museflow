# API conventions

Set by #252, so that every route answers the same way.

## Errors: problem details (RFC 9457)

Each domain exception maps to a status code and a `code`; the routes catch none. The body is a *problem details*
object:

```json
{
  "type": "about:blank",
  "title": "Conflict",
  "status": 409,
  "detail": "A job of this kind is already pending or running",
  "instance": "/api/v1/tracks/streaming-history",
  "code": "job_already_active"
}
```

A client switches on `code`, never on `detail`:
- The detail is English prose that may change; the code is a stable value of the `ProblemCode` enum of
  `openapi.json`, which the web client translates.
- Several problems share a status. A `401` with `access_token_expired` refreshes the token silently; any other `401`
  logs out.
- A problem and a failed job's error of the same meaning share one code value, so one translation serves both.
- The errors of the framework itself get a generic code by status: `not_found` for an unknown route,
  `method_not_allowed`, `http_error` for the rest.

| Status | When |
|---|---|
| `400` / `422` | A malformed request: `errors` lists where and why, each error once, never the value sent, which may be a password |
| `401` | No valid access token |
| `403` | An inactive account, or a wrong current password on an account change or deletion: the access token is fine |
| `404` | Not found, **or another user's**: a client never learns that an ID exists |
| `409` | A conflict with the current state: a job of this kind already running, nothing for a job to work on, or no device to play on |
| `413` | An uploaded archive too large |
| `429` | A rate limit (#264), or the user's LLM quota used up (#263), with `Retry-After` |
| `500` | Anything unmapped: a generic body, the traceback in the logs only |
| `502` / `503` | A provider called inside the request still fails past its adapter's retries (`ProviderRequestError`), or rate limits it: nothing was changed. Also `503` when the rate limiter of the authentication cannot answer, or the storage of an upload |

## A request ID on every answer (#503)

Every answer, errors included, carries an `X-Request-ID`: a user reports it with an error, and the owner finds the
request's logs (their `request_id`) and its trace (the `request.id` attribute of its span).

- The client may send its own, to join its logs to ours: kept when it is short and of safe characters, replaced
  otherwise, so that it is safe in a log line.
- Otherwise the ID is the trace's, when [tracing](../system-design/distributed-tracing.md) is on, a random one when
  it is off.

## Pagination: offset, then cursor where a collection grows

- **Offset by default**: `limit` and `offset`; the response holds `items`, `total`, `limit`, `offset`.
- **The unrated tracks page by offset too**, so that every list answers one shape. A rated track leaves the list and
  shifts the next pages: the client rates a page, then asks the first one again.
- **Cursor for the tracks (#259)**: a track added or deleted between two pages shifts none. The response holds a
  `next_cursor` instead of a `total`: [Keyset pagination](../system-design/keyset-pagination.md#in-museflow).
- **No page for the stats (#256)**: a ranking takes a `limit` only, up to 200 rows.

```json
{"items": [], "total": 134, "limit": 20, "offset": 40}
{"items": [], "next_cursor": "eyJrIjoi4oCmIiwiaWQiOiLigKYifQ"}
```

## The contract: `openapi.json` (#376)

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
- **Shaped for a generated client** (#499): each operation ID is the route's name, the function the client calls;
  every schema has a name of its own, never one spelled from a Python type; each route declares what it answers, its
  `422` and its headers (`Retry-After`, `Location`) included. A limit a client checks before sending (the size of the
  history archive) is a constant of the contract, never a setting that could differ between deployments.
