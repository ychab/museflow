# API conventions

Set by #252, so that every route answers the same way.

## Errors: problem details (RFC 9457)

Each domain exception maps to a status code; the routes catch none. The body is a *problem details* object:

```json
{
  "type": "about:blank",
  "title": "Conflict",
  "status": 409,
  "detail": "A job of this kind is already pending or running",
  "instance": "/api/v1/tracks/streaming-history"
}
```

| Status | When |
|---|---|
| `400` / `422` | A malformed request: `errors` lists where and why, one error per invalid parameter, never the value sent, which may be a password |
| `401` | No valid access token |
| `403` | An inactive account, or a wrong current password on an account change or deletion: the access token is fine |
| `404` | Not found, **or another user's**: a client never learns that an ID exists |
| `409` | A conflict with the current state: a job of this kind already running, or nothing for a job to work on |
| `429` | A rate limit (#264), or the user's LLM quota used up (#263), with `Retry-After` |
| `500` | Anything unmapped: a generic body, the traceback in the logs only |
| `502` / `503` | A provider called inside the request still fails past its adapter's retries (`ProviderRequestError`), or rate limits it: nothing was changed. Also `503` when the rate limiter of the authentication cannot answer |

## Pagination: offset, then cursor where a collection grows

- **Offset by default**: `limit` and `offset`; the response holds `items`, `total`, `limit`, `offset`.
- **The unrated tracks page by offset too**, so that every list answers one shape. A rated track leaves the list and
  shifts the next pages: the client rates a page, then asks the first one again.
- **Cursor for the tracks (#259)**: thousands of rows, where an offset re-reads every skipped one. The response holds
  a `next_cursor` instead of a `total`. Detailed below.
- **No page for the stats (#256)**: a ranking takes a `limit` only, up to 200 rows.

```json
{"items": [], "total": 134, "limit": 20, "offset": 40}
{"items": [], "next_cursor": "eyJrIjoi4oCmIiwiaWQiOiLigKYifQ"}
```

### The cursor of the tracks (keyset)

```mermaid
flowchart TB
    P1["Page 1<br/>ORDER BY name, id<br/>LIMIT 21"] --> K["Its last track:<br/>(Creep, 7f3…)"]
    K --> C["next_cursor:<br/>that key, as base64 JSON"]
    C --> P2["Page 2<br/>WHERE (name, id) > (Creep, 7f3…)"]
    I["A track added meanwhile"] -. "sorted before the key:<br/>no page shifts" .-> P2
```

- **A key, not a count**: a page starts after the last track read. An offset counts rows: a track added before the
  page shifts it, and the database reads every row it skips.
- **One more than asked**: 21 rows read for 20 tells whether a next page exists, without a `COUNT` of the rest.
- **The index `(user_id, name, id)`** gives the sort: a page starts at its key, instead of sorting all of the user's
  tracks each time.
- **Opaque, unsigned**: the client only sends it back. It holds the user's own values, and every query keeps its
  `user_id`: a forged one only moves where their own search starts; an unreadable one is a `422`. The filters are not
  in it: the client sends the same ones from page to page.
- **No relevance order**: a sort by relevance depends on the search typed, so no index holds it; it would page by
  offset instead.
- **A showcase choice, made knowingly**: a library of a few thousand tracks pages fine by offset. The cursor is
  built here to learn it, where it would matter first if the volume grew.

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
