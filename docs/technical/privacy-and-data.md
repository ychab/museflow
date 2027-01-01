# Privacy & data

MuseFlow handles a sensitive dataset: years of listening behaviour. This page states what is stored, what is discarded, what leaves the server, and where the design falls short. It is a description of the code as it stands, not a compliance statement.

```mermaid
flowchart LR
    EXP["Spotify export<br/>(uploaded, or on the server's disk)"] -->|"parse: keep 5 fields"| IMP["Import"]
    IMP --> DB[("PostgreSQL<br/>tracks, plays, ratings, profiles,<br/>playlists, jobs, OAuth tokens (encrypted)")]
    DB -->|"artist - title, dates, play counts,<br/>ratings, tags, profile, blacklist"| ORT["OpenRouter gateway"]
    ORT -->|"same prompt, ZDR routing"| LLM["Model provider<br/>(Google, OpenAI, Anthropic...)"]
    LLM --> ORT
    ORT -->|"profile, suggestions, tags"| DB
    DB -->|"search queries, playlist writes,<br/>playback control"| SPO["Spotify Web API"]
    SPO -->|"catalogue matches,<br/>playlist id"| DB
    COV["Album covers<br/>(cached in Redis)"] -->|"track IDs"| SPO
    SPO -->|"image URLs,<br/>also from the searches"| COV
    U["User"] -->|"email, password hash,<br/>OAuth consent"| DB
    GOO["Google login<br/>(if enabled)"] -->|"email, Google's user ID"| DB
    DB -->|"address, link"| SMTP["SMTP relay"]
    DB -->|"end of a job, encrypted"| PUSH["Push services of the browsers<br/>(if enabled)"]
    EXP -->|"upload, as is,<br/>until its import ends"| S3["S3 bucket<br/>(if enabled)"]
    S3 --> IMP
    DB -->|"daily dump<br/>(production)"| BAK["Backups on Cloudflare R2"]
```

MuseFlow runs on one server, rented by its owner from Hetzner, for a few users: five at most, the cap of a Spotify app in development mode. The only outbound traffic is to OpenRouter (which forwards the prompts to one model provider), to Spotify, to the SMTP relay that sends the emails (the address and a link), to [the push services of the browsers](#to-the-push-services) when the notifications are configured, to [Google](#to-google-for-the-login) when its login is, and, when the uploads are kept [in a bucket](#to-the-bucket-of-the-uploads), to the service hosting it; in production, [the backups](#to-the-host-and-the-backups) also go to Cloudflare. Nothing phones home. The [traces and metrics](observability.md), off by default, go where the operator points them (the stack's Grafana in development). The metrics carry counts and durations only, their attributes from closed lists (a route, a status, a job kind), never a user. The [traces](../system-design/distributed-tracing.md#in-museflow) carry the SQL without its parameters, the URLs without their query (a taste profile's name stays in its path), the client's address and user agent, and the IDs of users and jobs. Accepted risk until [museflow-infra#9](https://github.com/ychab/museflow-infra/issues/9): a job failing on a provider call records its error, which names the URL with its query. The calls to OpenRouter and Spotify carry a random trace ID in their headers.

## What is stored

| Data | Where | Notes |
|---|---|---|
| Tracks: name, artists, album, provider ids, tags | `museflow_track` | A catalog shared by the users, with no link to any of them ([Data model](data-model.md#track-and-its-plays)) |
| A user's tracks: source, rating, rating skipped | `museflow_user_track` | One row per user and track |
| Plays | `museflow_track_play` | One row per play: the user's track and its timestamp |
| Skips | `museflow_track_skip` | One row per listen the user cut short: the user, the track and its timestamp |
| Taste profiles | `museflow_taste_profile` | LLM-generated JSON, including a narrative summary of the listener |
| Playlists and membership | `museflow_playlist`, `museflow_playlist_track` | Includes the reasoning and the prompt used |
| Verdicts on the playlists | `museflow_playlist_verdict` | Up or down, with a reason. Kept once the playlist is deleted, with its type, its focus, the run that made it and the counts of its ratings, but no title, prompt or track; deleted with the account |
| Blacklist | `museflow_blacklist_*` | Artists and tracks the user excluded |
| LLM usage and budgets | `museflow_llm_usage`, `museflow_llm_budget` | Calls, tokens and cost per run, step and model, no prompt or reply content; what a user may spend per period. |
| Jobs | `museflow_job` | The parameters of a flow queued through the API (a playlist prompt included), its result or error; deleted once past its retention, 30 days by default |
| User | `museflow_user` | Email, Argon2 password hash, language, and the settings of the clients (the theme or the rating mode, for example), short texts the backend stores without interpreting them |
| Google account of a user | `museflow_user_identity` | Google's own ID of the user, for those who log in with Google. Deleted with the account |
| API sessions | `museflow_user_session` | One row per login on a device: the SHA-256 of its refresh token, never the token, and its expiry |
| Push subscriptions | `museflow_user_push_subscription` | One row per session at most: the address of the device at its browser's push service, and its two keys. In clear, an accepted risk: whoever reads an endpoint knows the address of a device, though its push service should refuse a sender without the server's VAPID key. Deleted with the session (a logout, a password change; an expired one, at the user's next login), when the device turns the notifications off, when its push service no longer knows it, or when another session sends the same address |
| Email links | `museflow_user_email_token` | The address and the SHA-256 of the link's secret, deleted once expired |
| Rate limit counters | Redis | Keyed by the SHA-256 of an email or an address, never in clear; they expire with their window |
| Album covers | Redis | The URLs of a track's cover, keyed by its Spotify ID, no user. They come from a client's request, or from the searches of a discovery or an exploration. They expire after `MUSEFLOW_ALBUM_COVER_CACHE_TTL`, as Spotify allows only a temporary copy |
| Progress of a running job | Redis | Its current step and counts, keyed by the job's ID: no track, no artist, no user. It expires after `MUSEFLOW_WORKER_JOB_STALLED_AFTER` (1 hour by default) |
| Spotify OAuth tokens | `museflow_provider_auth_token` | Access and refresh token, encrypted (see [Hash, sign, encrypt](../system-design/hash-sign-encrypt.md#encrypt-the-provider-tokens-250)) |
| Raw export files | Wherever the user keeps them; the upload in the file storage during its import: a directory (`MUSEFLOW_FILE_STORAGE_DIR`, `.storage/` by default) or [a bucket](#to-the-bucket-of-the-uploads) (`MUSEFLOW_FILE_STORAGE=s3`) | An upload to the API is kept there until its job ends. The history files extracted from it, or copied by `tracks history`, stay in a temporary directory of the machine that imports them, deleted after the import, also when it fails. The originals are never modified |

## What is dropped at import

A Spotify extended streaming-history export contains much more than listening data. Each entry carries fields such as `ip_addr`, `conn_country`, `platform`, `reason_start`, `reason_end`, `shuffle`, `skipped`, `offline`, `incognito_mode`, and episode and audiobook fields. The importer ([`providers/spotify/history.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/providers/spotify/history.py)) reads only:

| Kept | Used for |
|---|---|
| `ts` | Timestamp of a play or a skip, one row each |
| `ms_played` | Only to tell a play (90 seconds or more) from a shorter listen; not stored |
| `reason_end` | Only to tell a skip (the next or previous button) from another short listen, dropped; not stored |
| `spotify_track_uri` | Track id (entries without a valid `spotify:track:` URI are skipped, which also drops podcast episodes and audiobooks) |
| `master_metadata_track_name` | Track name |
| `master_metadata_album_artist_name` | Artist |
| `master_metadata_album_album_name` | Album |

IP address, country, device platform and the rest of the playback behaviour are never read into the application's data structures (`StreamingHistoryEntryInput` has six fields, one of them the skip flag), so they cannot reach the database, a prompt or a log. The raw files do hold them, for as long as [the file storage](#to-the-bucket-of-the-uploads) keeps them. Each play or skip keeps its timestamp alone.

## What leaves the server

### To OpenRouter and the model provider

Requests go to OpenRouter, authenticated with an API key sent in the `Authorization: Bearer` header. OpenRouter forwards each prompt to one provider endpoint serving the requested model, so two parties see it: the gateway and the provider. Every request asks for:

- `zdr: true` (`OPENROUTER_ZDR`, on by default): only route to endpoints OpenRouter lists as Zero Data Retention, which do not train on the prompts. It is not the same as never stored, see below;
- `data_collection: deny`, always: never route to an endpoint whose provider declares collecting user data (for instance to train on it), even with ZDR turned off.

**What ZDR does not promise.** That list includes *Safety Retention* endpoints, which may keep any prompt, flagged or not, to detect abuse, unless the OpenRouter account is set to "ZDR only" ([its doc](https://openrouter.ai/docs/guides/features/zdr)). Every endpoint of the Google models MuseFlow uses by default is one (public list read on 2026-12-30). Google's rule is narrower: it may keep a flagged prompt up to 90 days, never to train. "ZDR only" would leave four of the five steps with no endpoint, so the risk is accepted.

A model with no ZDR endpoint is refused: each command checks the public ZDR endpoint list before its first paid call, and OpenRouter answers 404 if a request gets through anyway. No user id, email, IP address or Spotify identifier appears in any prompt builder (`advisors`, `profilers` and `enrichers` under `museflow/infrastructure/adapters/`).

| Call | Content sent |
|---|---|
| Profile segment | The tracks played in a listening period, 2,000 at most, one line each: plays in the period, rating if any, artists and title; the period's dates and plays |
| Profile merge, reflect | The profile JSON built so far (tags, weights, eras, traits) |
| Advisor | Text summaries derived from the profile, up to 200 highly rated and 50 low-rated tracks (artist and title), the exclusion and already-known lists for the session, blacklisted artists and tracks, and the prompt the user typed, if any |
| Enricher | A list of `{index, title, primary_artist}` |

Two properties to be aware of. First, the listening history itself is sent (as artist-and-title lines with dates), because that is the input the profile is built from; a taste profile is also a behavioural summary of its owner. Second, the `playlist discover` prompt is free text forwarded verbatim, so what the user writes there leaves the server too.

### To Spotify

| Interaction | Content |
|---|---|
| OAuth | Client id and secret, authorisation code exchange, token refresh. Scopes requested: `playlist-modify-public`, `playlist-modify-private`, `user-modify-playback-state`, `user-library-modify` |
| Search | `track:"..." artist:"..."` queries built from LLM suggestions |
| Playlist writes | Create a playlist (private by default, description `Auto-generated by museflow`), add tracks in batches of 100, delete a playlist |
| Playback | Start a track on the user's active device, at a position, or pause it, when the user asks for it |
| Track duration | The Spotify ID of the track a client plays, asked with the application's own token, no user's. Not stored |
| Album covers | The Spotify IDs of the tracks a client shows, asked with the application's own token (client credentials), no user's. The client then loads the images from Spotify's servers, which see its IP address |

The listening history is **not** read from Spotify's API; it comes only from the export file. No read scope on the user profile or email is requested.

### To Google, for the login

Only for a user who chooses to log in with Google, and with `GOOGLE_CLIENT_ID` set ([how](api-authentication.md#login-with-google-653)).

| Who | What it learns or gives |
|---|---|
| Google | That this person logs in to MuseFlow, and when, with their browser's IP address, as on any of its pages |
| MuseFlow | The email and Google's ID of the user (`openid email`): no name, no picture, no access to anything else. Google's tokens are not stored |

### To the push services

Only for a device whose user turned the notifications on, and with `WEB_PUSH_VAPID_PRIVATE_KEY` set. The push service of the browser's vendor (Google, Mozilla, Apple, Microsoft) receives, when a job ends ([how](api-and-workers.md#the-end-of-a-job-is-pushed)):

| What | Content |
|---|---|
| The notification | The job's kind, ID and status, encrypted for the device: the push service can't read it |
| The address of the device | Its own, which it gave the browser |
| The server's identity | Its public VAPID key and the contact address of its owner (`WEB_PUSH_VAPID_SUBJECT`) |

It learns that a device was notified, and when. The address and the keys of a device stay out of the logs and the errors, and the send is not traced: a span would record the address.

### To the bucket of the uploads

Only with `MUSEFLOW_FILE_STORAGE=s3`, as in production, where the bucket is on Cloudflare R2 ([its setup](api-and-workers.md#on-a-bucket-in-production)). Off by default: the files then stay on the server's disk.

| What | Content |
|---|---|
| The uploaded archive | The export as Spotify made it, **IP addresses included**, with any other file the user left in it |
| Its object name | The user's and the job's IDs; no email, no file name |

The history files extracted from it never go there: they stay on the worker's disk, for the time of the import.

- **How long**: until the import ends, usually minutes. The sweep deletes what a dead process left, an hour after its last write, the files of a deleted account included; a rule of the bucket deletes anything older than 3 days.
- **Who can read it**: the bucket is private, its key limited to it, and the transfers use `https`.
- **Accepted risk**: the host can read the archives. R2 encrypts them at rest with keys of its own, and MuseFlow adds no encryption. The European Union jurisdiction of the bucket says where the files are stored, not which law its host answers to: Cloudflare is an American company, which a court of its country may order to hand data over. A European host is a change of settings, as any service speaking the S3 API will do.

### To the host and the backups

Production is planned, not deployed yet: this section, and the mentions of Hetzner and R2 backups on this page, describe it.

| Who | What it can read |
|---|---|
| Hetzner, which hosts the server | The disk: the database, the logs, the uploads kept on it. Only the provider tokens are encrypted by MuseFlow |
| Cloudflare, which hosts the backups ([museflow-infra](https://github.com/ychab/museflow-infra/blob/main/docs/backup.md)) | A daily dump of the whole database, encrypted at rest with its own keys only, in the European Union jurisdiction |

Three dumps are kept, so the data goes back three days, as long as the daily job succeeds: a failing job leaves the last good ones in place.

The logs are rotated by size, not by age: a quiet server keeps them long.

## Deleting an account

`DELETE /users/me` and `users delete` erase every row tied to the user, the pending email links included. What remains:

| What remains | Where | How long | Who can read it |
|---|---|---|---|
| The tracks listened to, with no link to the user (gap 7) | Shared catalog | No limit | The owner, the host, and the users who import the same track |
| Everything the database held | Backups | 3 days, while the daily job succeeds | The owner, Cloudflare |
| IDs of the user and of their jobs, tied to nobody. In the logs, at times a taste profile's name, a playlist's title, an artist or a search query too | Logs; dead letters of the queue | Until rotated by size; until the owner purges the queue | The owner, Hetzner |
| A value PostgreSQL refused, possibly an email ([museflow-infra#41](https://github.com/ychab/museflow-infra/issues/41)) | PostgreSQL's log | Until rotated by size | The owner, Hetzner |
| The traces, only if enabled: IDs, client's address and user agent | Where the operator sends them | The retention of that backend | The owner, that host |
| An upload whose import had not ended | Disk or bucket | About an hour; 3 days at most in the bucket | The owner, the host of the files |
| Rate limit counters, keyed by a hash | Redis | Their window | The owner, Hetzner |
| The emails sent | SMTP relay, the user's mailbox | The relay's own policy | The relay, the user |
| Prompts a safety classifier flagged | Google | Up to 90 days | Google |
| The access given to the app, for a user who logged in with Google | Google | Until the user removes it in their Google account | The user, Google |
| The playlists, and the access given to the app | Spotify | Until the user removes them in their Spotify account | The user, Spotify |

## Secrets handling

- Configuration comes from environment variables and an optional `.env`, loaded by `pydantic-settings` (`SPOTIFY_*`, `OPENROUTER_*`, `DATABASE_*`, `S3_*`, `GOOGLE_*`, `WEB_PUSH_*`, `MUSEFLOW_*`). `.env` is git-ignored; `.env.example` holds placeholders. `MUSEFLOW_JWT_SIGNING_KEY` (signs the API's JWT) and `MUSEFLOW_PROVIDER_TOKEN_ENCRYPTION_KEY` (encrypts the provider tokens) are two distinct keys of at least 32 characters each. The secrets (`OPENROUTER_API_KEY`, `SPOTIFY_CLIENT_SECRET`, `GOOGLE_CLIENT_SECRET`, `MUSEFLOW_JWT_SIGNING_KEY`, `MUSEFLOW_PROVIDER_TOKEN_ENCRYPTION_KEY`, `S3_SECRET_ACCESS_KEY`, `WEB_PUSH_VAPID_PRIVATE_KEY`) are `SecretStr`, masked in any `repr` or dump of the settings, as are the passwords and the connection URLs of the database, the broker and Redis (`DATABASE_URI`, `BROKER_URL`, `REDIS_URL`: a `Secret` of a URL type, which still checks the scheme at startup), and `OPENROUTER_BASE_URL` only accepts `https`, since every request carries the key and the listening history; `S3_ENDPOINT` does too, except on localhost.
- Passwords are hashed with Argon2. OAuth `state` values come from `random.SystemRandom`, are single-use and expire after 10 minutes.
- An OAuth flow ends only for the user who started it (#101): the state is stored with that user, and the API accepts the code only with their Bearer token ([Binding a flow to its user](../system-design/flow-binding.md#in-museflow)). Each flow, step by step: [OAuth flows](oauth-flows.md).
- Logging policy forbids secrets (tokens, passwords, API keys); logs carry user ids, not emails. A grep of the logging calls finds no token or key being logged. This is enforced by convention and review, not by a redaction layer. The domain objects and the application's inputs and outputs keep the tokens, secrets, passwords, hashes, emails and push subscriptions out of their `repr`, which a log or an f-string falls back to. By default, a database error, a migration's included, hides the values of its statement, in the logs as in the traces; development shows them ([Writing a log](logging.md#writing-a-log)). Two accepted risks: asyncpg quotes the start of a value it can't encode, which only a bug passes; and PostgreSQL writes the refused values to its own log until [museflow-infra#41](https://github.com/ychab/museflow-infra/issues/41). A validation error still quotes the input it refuses, except those of the users, of the provider tokens, of an entry of the streaming history, of a Spotify token response, of Google's answer to a login and of the settings. When an LLM reply is unusable, the warning carries the failure kind only; the start of the reply, which may quote the user's taste, is logged at DEBUG.
- The tests use dummy credentials set in `pyproject.toml`; WireMock stands in for the outside APIs (Spotify, OpenRouter, Google) and a local Garage for the bucket, so the test suite never sends real data anywhere.

## Left out on purpose

MuseFlow serves a family. The GDPR's household exemption may apply to that, but it is read strictly, and it falls if the app opens to anyone else.

| Left out | Why |
|---|---|
| A command exporting all of a user's data | A handful of relatives: a request is answered by hand. The right stays, only the tool is missing |
| Erasing a user from the backups | They expire in 3 days; rewriting them could break the only way back |
| Encrypting the backups ourselves | One more key, whose loss makes them useless |
| Cleaning the logs line by line | They rotate, and only the owner and the host read them. They name the user by a UUID, tied to nobody once the account is gone |
| Deleting the user's Spotify playlists with the account | They are theirs, in their own account |
| Purging inactive accounts | Expected of a public service; here the owner knows every user, who can delete their account at any time |
| Encrypting the history in the database | SQL has to read it, and the key would sit next to it |
| A record of processing, a DPO, an impact assessment, a cookie banner | Out of proportion for a family; the web client has no tracker |

## Known gaps

!!! warning "Stated plainly"
    These are real limitations of the current implementation. None is hidden by the design; each is a conscious scope decision for a showcase serving a few users, and each would need work before a public service.

1. **Email is the user identifier.** The operator's CLI selects a user by `--email` or `MUSEFLOW_CLI_DEFAULT_EMAIL`, and email is stored in clear in `museflow_user`. It is never sent to OpenRouter or Spotify, but it is the key people type into shell history unless they use the setting. A random handle or the internal UUID would be a better key.
2. **Data retention rests on declared policies.** ZDR and `data_collection: deny` are routing filters applied by OpenRouter to the policies providers declare; MuseFlow cannot verify them. The gap is real: in November 2026, OpenRouter removed 125 endpoints from ZDR after researchers reported providers not upholding their data policies, a prompt leak among them ([its post](https://openrouter.ai/blog/announcements/data-processing-incidents-on-inference-providers/)). OpenRouter's own prompt logging is an account setting, outside the code, and nothing in MuseFlow detects or warns about it. Setting `OPENROUTER_ZDR=false` widens the routing to endpoints without a ZDR policy; `data_collection: deny` still excludes those that declare collecting user data.
3. **OAuth tokens are encrypted, the key rotated by hand.** `museflow_provider_auth_token` holds the access and refresh tokens encrypted with AES-SIV (#250), decrypted only when read; the rest of the database has no application-level encryption. The key sits in the environment next to the database credentials, so the encryption protects against a leaked dump or backup, not against a compromised host. The key rotates without a reconnect (#286): the former key stays a fallback that still decrypts until `provider reencrypt-tokens` encrypts every token again with the new one; nothing checks that the command ran before the fallback is dropped. The `provider info` command masks the tokens unless `--show-tokens` is passed, which asks for a confirmation first. Details: [Hash, sign, encrypt](../system-design/hash-sign-encrypt.md#encrypt-the-provider-tokens-250).
4. **No retention policy for the music data.** Tracks, plays, ratings, profiles and playlists stay until deleted by hand, through the API or the CLI; deleting the account erases the rest ([what remains](#deleting-an-account)). The verdict on a deleted playlist stays until the account is deleted, as no route reaches it any more. Only the technical records expire: the jobs, the uploads and the email links, deleted by [the sweep](../system-design/api-and-long-work.md#the-sweep-what-no-attempt-is-left-to-do-299), and the expired sessions, with their push subscription, at their user's next login.
5. **Flows commit step by step, not as one transaction.** Use cases open one short transaction (a unit of work block) per step, deliberately: most flows (profile build, enrichment, history import) produce a partial state that is incomplete but valid, and keeping that progress (often paid LLM work) beats rolling it back; a re-run completes it. Remote side effects run first: `playlist discover` creates the Spotify playlist before writing anything locally, so a provider failure leaves no trace. Where a partial state would be wrong, the local writes share one transaction: `discover` saves its tracks and its playlist together, or neither. What remains: a database failure right after a remote call leaves an orphan remote playlist (or, for `playlist delete --remote`, a local row whose remote playlist is gone). A purge of orphans is a possible follow-up.
6. **No route tells which emails have an account, within two accepted risks.** `/users/login` answers the same way, in the same time, for an unknown email and a wrong password; `/users/register`, `/users/password/reset` and `/users/me/email` answer `202` whatever the address, as one email is sent either way (#391, #392, #393, see [API authentication](api-authentication.md#email-change-through-a-link-393)). What remains: the free branch writes its link too, about a millisecond the time of an email send hides; and anyone can fill the `email:recipient` limit of an address, which then gets none of these emails for an hour. Rate limits bound the guessing (#264); see [the authentication routes](../system-design/rate-limiting.md#the-authentication-routes-264).
7. **The track catalog is shared, and outlives the accounts (#473).** A track stays once its last listener is gone, as its tags were paid for. Three accepted risks, with a handful of users who know each other:
    - whoever reads the database can guess whose tracks were left by a deleted account;
    - tags present right after an import tell a user that someone had the track before them;
    - the first import of a track gives its name and its Spotify ID to everyone, unchecked, as checking each one would exhaust Spotify's rate limit: a forged export could make a track play another one for the others, or put instructions in its name, which goes into the prompts of its other listeners.
