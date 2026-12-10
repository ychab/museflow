# Keyset pagination

A page starts after the last row of the previous one, found by its sort key: no row is counted, skipped or shown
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
    {"id": "client", "name": "Client", "color": "grey"},
    {"id": "api", "name": "API", "color": "teal"},
    {"id": "db", "name": "Database", "color": "indigo"}
  ],
  "steps": [
    {"phase": "By offset"},
    {"from": "client", "to": "api", "text": "Page 1: <code>offset=0</code>, 20 rows"},
    {"from": "api", "to": "db", "text": "<code>ORDER BY name, id LIMIT 20 OFFSET 0</code>: rows 1 to 20"},
    {"note": "db", "text": "Meanwhile, a row is added, sorted among the first 20"},
    {"from": "client", "to": "api", "text": "Page 2: <code>offset=20</code>"},
    {"from": "api", "to": "db", "text": "<code>OFFSET 20</code>: reads 40 rows, drops the first 20", "style": "fail", "detail": "Page 1000 reads 20,000 rows to show 20"},
    {"note": "client", "style": "refused", "text": "Row 20 of page 1 shows again on page 2"},
    {"phase": "By key"},
    {"from": "client", "to": "api", "text": "Page 2: after the last row of page 1"},
    {"from": "api", "to": "db", "text": "<code>WHERE (name, id) > (its name, its ID) LIMIT 20</code>, through the index"},
    {"note": "client", "style": "done", "text": "The next 20 rows, whatever was added before them"}
  ]
}
</script>
</div>

Paging by offset counts rows: the database reads every row it skips, so a deep page costs as much as all those before
it. And a row added or removed before the page shifts it, so the client sees a row twice, or misses one.

## The principle

- **Keyset pagination** (the *seek method*): a page starts after the key of the last row read, `WHERE key > last`,
  instead of skipping a count of rows. An index on the sort reaches the key at once, whatever the depth; without one,
  each page sorts every row again, but still never shifts.
- **A unique key**: the sort ends with a unique column (an ID), so that two rows of the same name still have an
  order, and none falls between two pages. Several columns compare as one value: `(name, id) > (…, …)`.
- **A cursor**: the key of the last row, encoded for the client, which sends it back for the next page. **Opaque**,
  so the client never builds one, and the server may change what it holds.
- **One more than asked**: reading 21 rows for 20 tells whether a next page exists, without a count.
- **What a key can't do**: jump to page 50, or give a total, which only a count of every row knows.

| Pagination | A deep page | A row added before the page | Fits |
|---|---|---|---|
| Offset | Reads every row skipped | Shifts it: a row shown twice, or missed | Small collections, numbered pages |
| **Keyset** | Starts at its key through the index | Changes nothing after the key | Long or growing collections, infinite scroll |
| A server-side cursor | Held open by the database, read on | A snapshot: no change seen | Exports in one session; never across HTTP requests |

## In MuseFlow

The tracks page by key, sorted by name then ID (#259, #381):
[`track_search.py`](https://github.com/ychab/museflow/blob/main/museflow/application/use_cases/track_search.py),
[`outputs/pagination.py`](https://github.com/ychab/museflow/blob/main/museflow/application/outputs/pagination.py),
the cursor in
[`mappers/tracks.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/entrypoints/api/v1/mappers/tracks.py).
The other collections page by offset
([API conventions](../technical/api-conventions.md#pagination-offset-then-cursor-where-a-collection-grows)).

```mermaid
flowchart TB
    P1["Page 1<br/>ORDER BY name, id<br/>LIMIT 21"] --> K["Its last track:<br/>(Night Drive, 7f3…)"]
    K --> C["next_cursor:<br/>that key, as base64 JSON"]
    C --> P2["Page 2<br/>WHERE (name, id) > (Night Drive, 7f3…)"]
    I["A track added meanwhile"] -. "sorted before the key:<br/>no page shifts" .-> P2
```

- **One more than asked**: 21 rows read for a page of 20, no `COUNT`.
- **No index holds the sort any more**, an accepted cost: the name is in the shared catalog, the user in their own
  table (#473), and an index covers one table. Each page sorts the user's tracks: about 15 ms instead of 1, measured
  with 10,000 tracks each for 5 users. A copy of the name next to the user would bring the index back. The cursor stays
  for its other half: a track added or deleted between two pages shifts none.
- **Opaque, unsigned**: the client only sends it back. It holds the user's own values, and every query keeps its
  `user_id`: a forged one only moves where their own search starts; an unreadable one is a `422`. The filters are not
  in it: the client sends the same ones from page to page.
- **No relevance order**: its key would be a score of the search typed, computed again for each page; the name is a
  key the track already has.
- **A showcase choice, made knowingly**: a library of a few thousand tracks pages fine by offset. The cursor is
  built here to learn it, where it would matter first if the volume grew.

## At a larger scale

- **A cursor signed or encrypted** when it holds what the client must not read or change: another user's values, or
  the filters it was made for.
- **Pages in both directions**: a cursor for the previous page too, read with the sort reversed.
- **One index per sort offered**: each order the client may choose is a key of its own, and an index for it.
- **A search engine** for a sort by relevance: Elasticsearch's `search_after`, over a point in time that keeps the
  results still while the client pages.

MuseFlow needs none of them yet: one sort, a user's own tracks, a few thousand rows.
