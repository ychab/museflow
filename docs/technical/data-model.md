# Data model

PostgreSQL only, by design: the schema uses `JSONB`, `ARRAY`, `ON CONFLICT DO UPDATE` and `xmax`-based insert detection, and none of that is hidden behind a portable abstraction. Tables are prefixed `museflow_`. Every user-owned table reaches its user through foreign keys with `ON DELETE CASCADE`, directly or through its parent, so deleting a user removes all of their data. The tracks belong to no one: they are a catalog the users share.

```mermaid
erDiagram
    USER ||--o{ USER_TRACK : owns
    TRACK ||--o{ USER_TRACK : listened_to
    USER ||--o{ PLAYLIST : owns
    USER ||--o{ TASTE_PROFILE : owns
    USER ||--o{ BLACKLISTED_ARTIST : owns
    USER ||--o{ BLACKLISTED_TRACK : owns
    USER ||--o{ AUTH_TOKEN : owns
    USER ||--o{ AUTH_STATE : owns
    USER ||--o{ USER_IDENTITY : logs_in_with
    USER ||--o{ USER_SESSION : logs_in
    USER_SESSION ||--o| USER_PUSH_SUBSCRIPTION : notified_on
    USER |o--o{ LLM_USAGE : spent
    USER ||--o{ LLM_BUDGET : capped_by
    USER ||--o{ JOB : queues
    USER ||--o{ TASTE_PROFILE_BUILD : leases
    USER |o--o{ USER_EMAIL_TOKEN : confirms
    PLAYLIST ||--o{ PLAYLIST_TRACK : contains
    USER_TRACK ||--o{ PLAYLIST_TRACK : appears_in
    USER_TRACK ||--o{ TRACK_PLAY : played
    USER ||--o{ TRACK_SKIP : skips
    TRACK ||--o{ TRACK_SKIP : skipped
    TASTE_PROFILE |o--o{ PLAYLIST : guided
    TASTE_PROFILE |o--o{ LLM_USAGE : cost
    PLAYLIST |o--o{ LLM_USAGE : cost
    USER ||--o{ PLAYLIST_VERDICT : gives
    PLAYLIST |o--o| PLAYLIST_VERDICT : judged_by
    JOB |o--o| PLAYLIST : created
    JOB |o--o| TASTE_PROFILE_BUILD : runs

    USER {
        uuid id PK
        string email UK
        string hashed_password
        enum locale
        jsonb client_settings
        bool is_active
    }
    USER_IDENTITY {
        uuid id PK
        uuid user_id FK
        string issuer
        string subject
    }
    USER_SESSION {
        uuid id PK
        uuid user_id FK
        string refresh_token_hash
        string previous_refresh_token_hash
        timestamp expires_at
    }
    USER_PUSH_SUBSCRIPTION {
        uuid id PK
        uuid session_id FK, UK
        string endpoint UK
        string p256dh
        string auth
    }
    TRACK {
        uuid id PK
        string name
        jsonb artists
        string album_name
        string fingerprint UK
        jsonb provider_links
        array genres
        array moods
        array locales
    }
    USER_TRACK {
        uuid id PK
        uuid user_id FK
        uuid track_id FK
        int source
        int score
        bool rating_skipped
        int played_count
    }
    TRACK_PLAY {
        int id PK
        uuid user_track_id FK
        timestamp played_at
    }
    TRACK_SKIP {
        int id PK
        uuid user_id FK
        uuid track_id FK
        timestamp skipped_at
    }
    PLAYLIST {
        uuid id PK
        uuid user_id FK
        string provider
        string provider_id
        string type
        string title
        uuid profile_id FK
        text reasoning
        string focus
        uuid job_id FK
    }
    PLAYLIST_VERDICT {
        uuid id PK
        uuid user_id FK
        uuid playlist_id FK
        enum verdict
        enum reason
        enum type
        enum focus
        uuid run_id
        int tracks_count
        int rated_count
        int rated_sum
    }
    PLAYLIST_TRACK {
        uuid id PK
        uuid playlist_id FK
        uuid user_track_id FK
        int position
    }
    TASTE_PROFILE {
        uuid id PK
        uuid user_id FK
        string name
        jsonb profile
        string status
        bool is_default
        jsonb checkpoint_profile
        int checkpoint_batch_index
        jsonb checkpoint_periods
    }
    BLACKLISTED_ARTIST {
        uuid id PK
        string artist_name
        string fingerprint
    }
    BLACKLISTED_TRACK {
        uuid id PK
        string name
        string artist_name
        string fingerprint
    }
    AUTH_TOKEN {
        int id PK
        string provider
        bytes token_access
        bytes token_refresh
        timestamp token_expires_at
        timestamp connected_at
    }
    AUTH_STATE {
        int id PK
        string provider
        string state UK
    }
    USER_EMAIL_TOKEN {
        uuid id PK
        uuid user_id FK
        string purpose
        string email
        enum locale
        string token_hash UK
        timestamp expires_at
    }
    JOB {
        uuid id PK
        uuid user_id FK
        string kind
        string status
        jsonb input
        jsonb result
        text error
        timestamp published_at
        timestamp heartbeat_at
    }
    TASTE_PROFILE_BUILD {
        uuid id PK
        uuid user_id FK
        string name
        uuid build_id
        timestamp lease_until
        uuid job_id FK
    }
    LLM_BUDGET {
        uuid id PK
        uuid user_id FK
        string period
        numeric amount
    }
    LLM_USAGE {
        uuid id PK
        uuid user_id FK
        uuid run_id
        string operation
        uuid profile_id FK
        uuid playlist_id FK
        string step
        string model
        string reasoning_effort
        int calls
        int prompt_tokens
        int completion_tokens
        int reasoning_tokens
        numeric cost
        interval duration
    }
```

The diagram omits audit columns (`created_at`, `updated_at`, provided by a mixin), a few Playlist columns (`snapshot_id`, `prompt`) and the Job's start and end timestamps and its `trace_context`. Models live in [`museflow/infrastructure/adapters/database/models/`](https://github.com/ychab/museflow/tree/main/museflow/infrastructure/adapters/database/models); the matching frozen-dataclass entities live in [`museflow/domain/entities/`](https://github.com/ychab/museflow/tree/main/museflow/domain/entities).

## Track and its plays

```mermaid
flowchart TB
    T["<b>Track</b>, shared<br/>name, artists, album, links, tags"]
    UA["<b>User track</b> of A<br/>source, rating, rating skipped"] --> T
    UB["<b>User track</b> of B<br/>source, rating, rating skipped"] --> T
    PA["Plays and playlists of A"] --> UA
    PB["Plays and playlists of B"] --> UB
    SA["Skips of A"] --> T
```

A song is the same whoever listens to it, so it is stored once, with its tags, paid once (#453). What a user did with
it is theirs alone. A streaming-history export being an event log, one line per play, that makes three levels:

| Level | Table | Unique on | Rows for the author's history | What it serves |
|---|---|---|---|---|
| Track | `museflow_track` | `fingerprint` | ~11,300 after filtering | The song: identity, enrichment |
| User track | `museflow_user_track` | `(user_id, track_id)` | As many | The user's link to it: source, rating, playlists |
| Play | `museflow_track_play` | `(user_track_id, played_at)` | ~118,000 after filtering (~237,000 read) | When each track was listened to: play counts, first and last play, listening per period |
| Skip | `museflow_track_skip` | `(user_id, track_id, skipped_at)` | ~71,000 | When the user cut a track short: the tracks they probably dislike |

The figures come from the author's own export (see [What my data taught me](../product/insights.md)). Two
import filters shrink the data: listens shorter than the play threshold (90 seconds, `TRACK_PLAY_MIN_MS`; the CLI's
`--min-duration-played` changes it for a test) are no plays, and entries with no timestamp or no Spotify track id are
dropped (counted in the import report).

**A short listen the user ended is a skip.** Under the threshold, a listen ended by the next or previous button is
kept; one ended otherwise (a pause, the app closed) says nothing of the track and is dropped. A skip points to the
catalog, not to a user track: a track only skipped never joins the library, so it stays out of the stats, the
enrichment and the taste profile. Skips are events, as the plays, so that a re-import adds none twice.

**A track skipped again and again is rejected.** It is not in the library (never played), and was skipped at least 3
times over at least 2 days ([constants](https://github.com/ychab/museflow/blob/main/museflow/domain/const.py)): one
session of skips through a playlist is not a verdict. The rule is applied when read, so a play imported later takes
the track out. Discovery never offers a rejected track, and the advisor gets them as what to steer away from, after
the low-rated ones (#332). On the author's history, the rule rejects a few hundred tracks; a sample checked by ear
held no liked track.

The domain has the same split: a provider, the enricher and the advisor only see a `Track`; the profiler, which reads
the ratings, gets the `UserTrack`, which holds its `Track`.

- **Two IDs, never mixed**: in the code, `track_id` is the catalog's and `user_track_id` the user's. The API and the
  CLI only know the user's, which they call the track ID: the catalog's is never handed out.
- **Deleting stops at the user's track**: its plays and its places in the playlists go with it, the track and its
  tags stay, even with no listener left. The foreign key refuses to delete a track someone still has (`RESTRICT`).
- **The provider links are shared too**, so they no longer tell which provider a user got a track from. Accepted while
  Spotify is the only one.

**The plays are the only source of play data.** Every query that loads tracks joins
`TrackPlaySQLRepository.plays_summary()` ([source](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/database/repositories/track_play.py)),
a `JOIN LATERAL` subquery that counts each track's plays and takes the first and last, in one pass over the
`(user_track_id, played_at)` index; its columns also serve the date filters and the ordering. The model's `to_entity`
requires the three values, so a query that forgets the join does not type-check. The `UserTrack` entity carries them as
read-only fields: computed when loaded, never written. An earlier design stored them as columns, merged at each import: two sources of truth, and a timeline reduced
to the last play, which dated a track replayed years later by its last listen only (#139). A track with no play,
such as a discovery never listened to, has a count of 0 and no dates.

One count is kept all the same, for the enrichment alone: `museflow_user_track.played_count`, which ranks a
user's library without reading the plays ([Scheduled enrichment](llm-pipeline.md#scheduled-enrichment), #483).
It is no second source: the statement that inserts the plays adds the rows it really inserted, so it holds whatever the
import replays ([Idempotent writes](../system-design/idempotent-writes.md#in-museflow)). The reads keep the
`plays_summary()` count, which comes free with the dates.

Re-import is idempotent: the plays and the tracks are upserted on their unique keys, the tracks with a merge rule
per column ([Idempotent writes](../system-design/idempotent-writes.md)).

### Identity: the fingerprint

A track is identified by a **fingerprint**, not by a provider id: `normalize(name)|normalize(primary_artist)` ([`museflow/domain/utils/text.py`](https://github.com/ychab/museflow/blob/main/museflow/domain/utils/text.py)). Normalisation transliterates to ASCII, lowercases, strips bracketed `feat` / `remaster` / `live` / `edit` / `version` suffixes and punctuation. For example `My Song (Remastered 2011)` by `Some Artist` becomes `my song|some artist`.

Why not the provider id:

- **Cross-provider identity.** The same recording has different ids on different providers. `provider_links` is a JSONB list of `{provider, provider_id}` pairs, so one row can carry several.
- **Re-releases.** The same song appears under several Spotify ids (single, album, remaster). History import collapses them (their play times are merged) and the discovery filter excludes anything whose fingerprint is already known.
- **Blacklist and ratings follow the song**, not one catalogue entry.

The cost is false merges (two different songs with the same normalised title and primary artist) and false splits (spelling variants). One split is caught at discovery: the same song credited in another order (`A, B` against `B, A`) has another primary artist, so the known-tracks filter also drops a candidate whose normalised title (the fingerprint's part before `|`) the library holds with at least one credited artist in common. The fingerprint is computed in the entity's `__post_init__` and indexed; the unique constraint is `uq_museflow_track_fingerprint`, on the fingerprint alone.

!!! note "Uniqueness evolved"
    Commit `8b27c95` first made the constraint `(user_id, provider, fingerprint)`; `edb1fd9` ("splitting providers") replaced it with `(user_id, fingerprint)` plus the `provider_links` list; the shared catalog (#473) dropped the user. Neither the provider nor the user is part of uniqueness today.

### Bounds: one per word of the domain

A name has no natural length, but a row has one: each word of the domain gets its bound, a constant of the domain
([`domain/const.py`](https://github.com/ychab/museflow/blob/main/museflow/domain/const.py)) because the rule would
hold with another storage. Every entry checks it, as an outside value is never trusted. The columns of the names and
the fingerprint reuse it, so the database keeps its integrity whatever entry a bug lets through; the artists and the
provider IDs, stored as JSON, which no column bounds, have the checks of the entries as their only guard. The
provider links also grow from import to import, for every listener: the upsert stops adding at their bound.

| Word | Bound |
|---|---|
| A track's name, its album, an artist | 512 characters |
| The fingerprint | 2,048 characters |
| A provider ID | 512 characters |
| The artists of a track | 20 |
| The provider links of a track | 100 |
| A playlist's title | 512 characters |

| Entry | A value over its bound |
|---|---|
| API | `422` |
| Spotify (history, searches) | The track left out, with a warning, when its name or primary artist is too long, as they make its fingerprint; otherwise a featuring too long is dropped, an album emptied, the artists cut at 20 |

### Source, score and rating skip flags

| Field | Meaning |
|---|---|
| `source` | `TrackSource` is an `IntFlag` stored as an integer: `HISTORY = 1`, `DISCOVERY = 2`. A bit field rather than an enum so one track can be both (imported from history, or suggested then later heard) without a join table |
| `score` | Optional rating, `0` to `10` (`TRACK_SCORE_MIN/MAX`). `0` means actively disliked; an interactive rating that is at or below `DISCOVERY_BLACKLIST_SCORE_THRESHOLD` (3) prompts the user to blacklist the track and its artist, tracks at or above `DISCOVERY_LIKED_SCORE_THRESHOLD` (7) feed the advisor as taste anchors, capped by `DISCOVERY_LIKED_TRACKS_LIMIT` (200), and tracks at or below `DISCOVERY_DISLIKED_SCORE_THRESHOLD` (2) as what to steer away from, capped by `DISCOVERY_DISLIKED_TRACKS_LIMIT` (50) |
| `rating_skipped` | The user chose not to rate this track and not to be asked again |
| `enrich_retry_at` | Until when no enrichment picks the track: a run holds its batch, and a track left without an answer waits a day. `NULL`: free ([Scheduled enrichment](llm-pipeline.md#scheduled-enrichment)) |
| `genres`, `moods`, `locales` | Enrichment output (below). Postgres `ARRAY(String)` for the lists; `locales` holds ISO 639-1 codes of every sung language. `locales` is nullable and the distinction matters: `NULL` means never enriched (or the call failed) so the track is eligible for enrichment (after a day, for a failed call), `[]` means the model answered that there is no sung language (instrumental, or no reliable signal) so the track is not re-sent unless `--force` |

Discovery tracks are written to the same tables (without plays) so they are excluded from later sessions by the same fingerprint check as played tracks.

### Genre and mood vocabularies

Free-text tags from an LLM are not queryable or comparable, so enrichment and profiling are constrained to closed vocabularies defined in [`museflow/domain/enums.py`](https://github.com/ychab/museflow/blob/main/museflow/domain/enums.py) and grouped in [`museflow/domain/const.py`](https://github.com/ychab/museflow/blob/main/museflow/domain/const.py).

| Vocabulary | Size | Shape |
|---|---|---|
| `GenreTag` macro | 13 | Broad umbrella, for example `hip-hop`, `electronic`, `rock`, `jazz`, `world` |
| `GenreTag` meso | 60 | Sub-genre of a macro, for example `house`, `post-rock`, `neo-soul` |
| `GenreTag` micro | 93 | Finest level, optional |
| `MoodTag` | 12 | `energetic`, `chill`, `melancholic`, `upbeat`, `aggressive`, `romantic`, `focus`, `party`, `introspective`, `euphoric`, `peaceful`, `dark` |

A track's `genres` list is ordered `[macro, meso, micro?]`, so the first element is always the broadest class and the list is usable at any granularity without a separate column per level. The taxonomy is one flat enum with the level encoded by tuple membership (`GENRE_MACRO_TAGS`, `GENRE_MESO_TAGS`, `GENRE_MICRO_TAGS`), which keeps the stored value a plain string and lets a taxonomy change be handled by re-enriching (`enrich tracks --force`) rather than by a migration.

## Playlist: one entity, a type discriminator

`museflow_playlist` stores both kinds of playlists in one table with a `type` column (`PlaylistType`): `DISCOVERY` and `EXPLORE` (picked by the advisor, among new artists or among the favourite ones) and `HISTORY` (a persisted "best of" from the user's own library). They were once two separate concepts (an ephemeral playlist and a persisted discovery playlist) and were merged (commit `467a4ce`) so a new type does not need a new table. Columns specific to the advisor playlists (`profile_id`, `reasoning`, `prompt`, `focus`) are nullable and set only for those types, recording *why* the playlist exists. Membership and order live in `museflow_playlist_track` (`position`).

`profile_id` references the taste profile with `ON DELETE SET NULL`: deleting a taste profile keeps the discovery playlists it guided (they can still be listed and rated) and only drops the link. The column is informational: every read of a playlist joins the profile for its name. The API answers that name.

`job_id` references the job that created the playlist through the API (#267), `UNIQUE` and `ON DELETE SET NULL`: a
retry of the job finds the playlist it saved instead of creating another. It is empty for a playlist the CLI created.

`dominant_genre` is computed once, at the creation, and stored: the list of playlists shows it without reading their
tracks, and it stays the colour the user first saw. It is the most frequent macro genre, a tie broken by the order of
`GenreTag`, from the advisor's picks for an advisor playlist, from the catalogue's tags for a history one; empty when
no track had one. A `VARCHAR`, as the tracks' genres: a new tag needs no schema change.

### The verdict outlives its playlist

```mermaid
flowchart TB
    V["<b>Verdict</b><br/>up or down, a reason"] -->|"while the playlist exists"| P["Playlist<br/>its tracks, their ratings"]
    P -->|"deleted: the ratings are summed on the verdict"| V
    V -->|run_id| U["LLM usage<br/>the models of the run"]
```

The user says whether a discovery or an exploration is any good as a whole: up, down, or nothing, which is no row
(#543). It answers one question: do the generated playlists work for the users, not only for the author?

- **A table of its own, not columns of the playlist.** A bad playlist is the most likely to be deleted: its verdict
  gone with it, only the good ones would be left to count. `playlist_id` is `ON DELETE SET NULL`, and the verdict
  holds what the figures need without the playlist: its type, its focus, the run that made it, and the sums of its
  tracks' ratings, saved in the transaction of the deletion.
- **The figures stay, not the content:** no title, no prompt, no track. Deleting the account deletes its verdicts.
- **The run gives the models**, through `museflow_llm_usage`, whose link to the playlist is emptied by the deletion.
  A playlist made by several models, when a fallback served, counts in each.
- **Accepted bias:** a playlist deleted without a verdict no longer counts, nor do the ratings of its tracks.

The operator reads them with [`playlist quality`](../user-guide/cli/commands/playlist.md#playlist-quality).

## Taste profile

`museflow_taste_profile` holds one named profile per user (`UNIQUE (user_id, name)`). The profile itself is a `JSONB` document typed by the `TasteProfileData` TypedDict in the domain:

| Section | Content | Produced by |
|---|---|---|
| `taste_timeline` | List of eras, the oldest first (displayed the latest first): label, start and end dates, a five-value technical fingerprint (energy, acousticness, rhythmic complexity, atmosphere, instrumentalness), dominant moods | segment + merge |
| `core_identity` | Long-term affinities, tag to weight in `[0, 1]` | segment + merge |
| `current_vibe` | What the latest batch reveals right now | segment + merge (replaced each time) |
| `personality_archetype`, `life_phase_insights`, `musical_identity_summary`, `behavioral_traits`, `discovery_style` | Narrative and numeric traits | final reflection |

Document storage fits because the profile is read and written as a whole, never queried by section, and its shape is owned by a prompt that will keep evolving. `logic_version` and `profiler_metadata` (the gateway and the model settings of each step) are stored beside it so a profile can be traced to the code and models that produced it.

**One default per user**, `is_default`: the profile that guides a discovery naming none. The first profile of a user
takes it from its first checkpoint, a build never moves it, and the most recently created profile left takes over a
default deleted. A partial unique index allows one at most; every write that may set it first locks the user's row, so
that two first builds at once don't both claim it.

**The checkpoint of a build** lives on the same row, in the `checkpoint_*` columns, while `status` is `BUILDING`
([Checkpoints](../system-design/checkpoints.md#the-taste-build-an-explicit-checkpoint-322)). `discover` refuses a
profile that is still `BUILDING`.

**One build at a time per profile**: a build first claims a lease on the name in `museflow_taste_profile_build`
(`UNIQUE (user_id, name)`), with a fencing token ([Leases and fencing tokens](../system-design/leases-and-fencing-tokens.md)).

## LLM usage

`museflow_llm_usage` keeps what the LLM calls cost: one row per run (a command or a job), step and model, with the reasoning effort (`ReasoningEffort`,
always sent, see [Model choice per step](llm-pipeline.md#model-choice-per-step)), the calls, tokens,
cost (`NUMERIC(12, 6)`, in USD) and the time spent waiting for the replies (`INTERVAL`). `run_id` groups the rows of one run and `operation` (`LLMOperation`) names the command:
`taste_build`, `discover`, `explore` or `enrich`. Rows are written batch by batch, each batch adding its calls, tokens,
cost and time to the rows of its run, whatever the outcome (see [Cost tracking](llm-pipeline.md#cost-tracking)): a
row's `created_at` dates the first batch of its run.

It is a table of its own rather than a `cost` column on the profile and the playlist, because some spending has no
entity to carry it: an enrichment, a dry-run discovery, a failed one, a build paused before its first checkpoint.
`profile_id` and `playlist_id` are nullable and use `ON DELETE SET NULL`, so deleting a profile or a playlist keeps
its cost history. An index on `(user_id, created_at)` serves the per-user overview.

Every row has its user, the enrichment's included, whose tags serve everyone
([Scheduled enrichment](llm-pipeline.md#scheduled-enrichment)). Deleting a user deletes their rows (`CASCADE`).

## Blacklist and authentication

- **Blacklist.** Two tables, `museflow_blacklist_artist` and `museflow_blacklist_track`, each unique on `(user_id, fingerprint)`. An artist fingerprint is just the normalised name; a track fingerprint is the same `name|artist` form as `museflow_track`. They are enforced twice at discovery time: sent to the advisor as "never suggest", and applied to the catalogue tracks before the advisor picks among them, so it never sees a blacklisted one.
- **Users.** `email` (unique, stored lowercased: another case is the same account), an Argon2 password hash (`NULL` for an account opened with Google, until it sets a password), and a `locale` (`en` by default), the language of the user's emails and of the prose the LLM writes for them. `client_settings` holds the settings of the clients (the theme, the rating mode) as one flat JSON object, text to text. The backend stores them without reading them, so a new one needs no schema change. A setting the backend has to read gets a typed column instead. A PATCH merges the keys, so a client never erases a setting that another client, or another version, wrote. The API issues JWT access tokens (HS256, 15 minutes by default); the CLI identifies a user by `--email` or `MUSEFLOW_CLI_DEFAULT_EMAIL` and does not authenticate.
- **Identities.** `museflow_user_identity` holds the Google account that logs in to an account: the `issuer` (Google) and the `subject`, Google's own ID of the user, which never changes, unlike an email. Unique on `(issuer, subject)`, and on `(user_id, issuer)`: one Google account per user, the last one linked ([Login with Google](api-authentication.md#login-with-google-653)).
- **Sessions.** `museflow_user_session` holds one row per login on a device: the SHA-256 of its current refresh token, of the one it replaced, and when it ends unless refreshed. Each access token names its session, checked at every request: deleting the row is a logout (see [Stateless tokens vs server sessions](../system-design/tokens-and-sessions.md#in-museflow)). An index on `user_id` serves the cleanup of a user's expired sessions at their next login.
- **Push subscriptions.** `museflow_user_push_subscription` holds where to push the notifications of a session's device, one row per session at most. It names the session, not the user: a logout or a password change deletes the session, so the subscription too, with no code of its own. An expired session keeps its row, and its subscription, until the user's next login: a sender checks `expires_at`. `endpoint` is unique too: a browser two accounts share notifies the last one that sent it. `ON CONFLICT` settles a race on one unique column and the table has two, so an advisory lock lets one write in at a time.
- **Email links.** `museflow_user_email_token` holds the links sent by email (a registration, a password reset, an email change): the SHA-256 of a random secret, the address, the purpose and the expiry. One live link per address and purpose, or per account and purpose for an email change, so a new link replaces the previous one; an index on `expires_at` serves the sweep, which deletes the expired ones. Only an email change's row names its user: a registration's address has no account yet, so its row keeps the `locale` of the account it creates instead.
- **Provider tokens.** `museflow_provider_auth_token` stores the Spotify access and refresh token per `(user, provider)`, and `museflow_provider_auth_state` stores the single-use OAuth `state`. Both tokens are stored encrypted, as `BYTEA` (see [Hash, sign, encrypt](../system-design/hash-sign-encrypt.md#encrypt-the-provider-tokens-250)). `connected_at` dates the last OAuth flow, which `GET /users/me` shows: a token refresh rewrites the row but leaves `connected_at` alone.

## Jobs and budgets

- **Jobs.** `museflow_job` holds one row per flow queued through the API: its kind, its status, its input and its
  result or error (`JSONB`). It is the source of truth of the workers and the outbox of the relay: [The jobs table](../system-design/api-and-long-work.md#the-jobs-table-298), [Transactional outbox](../system-design/transactional-outbox.md#in-museflow).
  The sweep deletes the jobs ended past their retention (`WORKER_JOB_RETENTION`, 30 days by default); `ON DELETE SET NULL` keeps what they made.
- **Budgets.** `museflow_llm_budget` holds what a user may spend per period, unique on `(user_id, period)`; a period
  without a row takes the default of the settings:
  [A paid job is capped by the user's budget](api-and-workers.md#a-paid-job-is-capped-by-the-users-budget).

## Migrations

The project keeps a single squashed Alembic migration (`migrations/versions/initial.py`), regenerated at each schema change during development, rather than data-backfill migrations (commit `2fdd158` squashed the earlier ones). A schema change ships the SQL that upgrades a database, and `make db-dump` dumps the whole database.
