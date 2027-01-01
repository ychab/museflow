# API

The API is how a user reaches MuseFlow: each user logs in to their own account, and the long flows (an import, a taste
build, a playlist) run as jobs in the background. This page gives the way through the routes; each route, its
parameters and its answers are in [`openapi.json`](https://github.com/ychab/museflow/blob/main/openapi.json), the
contract of the clients. Swagger (`/docs`) shows them too, for development only. `MUSEFLOW_API_DOCS_ENABLED=true`
turns it on, with ReDoc (`/redoc`) and `/openapi.json`; off by default, they answer `404`.

```mermaid
flowchart TB
    REG["register, then confirm<br/>with the emailed token"] --> LOG["log in"]
    LOG --> CON["connect Spotify"]
    CON --> UP["upload the streaming history"]
    UP --> JOB["a job: 202"]
    JOB --> FOL["follow it: GET /jobs/{id}"]
    FOL --> NEXT["build a taste profile,<br/>create playlists: jobs too"]
```

## Start the stack

In development, `make up` starts the stack with its tools: the emails land in Mailpit (<http://127.0.0.1:8025>), the
traces and metrics in Grafana (<http://127.0.0.1:3001>). An operator starts the stack alone, which reads the whole
`.env`:

```bash
docker compose up -d
```

The API answers on <http://127.0.0.1:8000>, its Swagger on <http://127.0.0.1:8000/docs>: `.envrc` turns it on in
development, `MUSEFLOW_API_DOCS_ENABLED=true` in `.env` elsewhere.

## Create an account

`POST /api/v1/users/register` takes an email and always answers `202`. A new address gets a link to the web client
(`MUSEFLOW_WEB_BASE_URL`) ending in `#token=…`: send that token with a password to
`POST /api/v1/users/register/confirm`, which creates the account and logs it in. An address that has an account gets a
notice, and one off `MUSEFLOW_REGISTRATION_ALLOWED_EMAILS` (unset: open to all) gets nothing. Why a link:
[Registration](../technical/api-authentication.md#registration-the-link-proves-the-email-391).

## Log in

`POST /api/v1/users/login` takes the email as `username` and the password, as a form, and returns an access token and
a refresh token. In Swagger, **Authorize** does the same with the email and the password, then sends the access token
with every request. It logs in on its own session: a logout from Swagger ends that one, not the session of tokens
copied from a manual login. The refresh and the logout: [Stateless tokens vs server sessions](../system-design/tokens-and-sessions.md#in-museflow).

`POST /api/v1/users/login/google` logs in with a Google account instead. The first time, it links the account of the same
address or creates one, only for an address Google hosts (Gmail, Google Workspace). It needs a web client, whose page
starts the login, and the `GOOGLE_*` settings:
[Login with Google](../technical/api-authentication.md#login-with-google-653).

## Connect Spotify

1. `POST /api/v1/spotify/connect?redirect_uri=…` returns the Spotify consent URL. The redirect URI must be one of
   `SPOTIFY_REDIRECT_URIS`, registered in the Spotify application.
2. Open that URL and accept: Spotify sends the browser to the redirect URI, with `code` and `state` in its query.
3. `POST /api/v1/spotify/connect/complete`, with the same `redirect_uri` in its query, takes that `code` and `state`,
   and only them: Spotify may add other parameters.

In development, without a web client, use the CLI's loopback URI, already registered for
[`provider connect`](cli/commands/provider.md#provider-connect): list
`http://127.0.0.1:<port>/cli/callback` in `SPOTIFY_REDIRECT_URIS`, its port that of
`MUSEFLOW_CLI_OAUTH_REDIRECT_PORT`. Nothing listens there, so the page does not load:
the address bar holds the `code` and the `state`.

The state is single use, even when the exchange fails: after a failed `connect/complete`, start again from `connect`.
The flow: [OAuth flows](../technical/oauth-flows.md#web-client).

## Import the history

`POST /api/v1/tracks/streaming-history` takes the export archive as it came from Spotify (see
[Spotify data export](spotify-data-export.md)) and answers `202` with a job. Every long flow does the same: the
taste build (`POST /taste-profiles`) and the playlists (`POST /playlists/discovery`, `/exploration`, `/history`).

A job sure to fail is refused before it is queued, with what to do in the message: an archive with no streaming
history file (`422`), no played track to build a taste profile from, no track for a history or exploration playlist
(`409`). A flow that calls an LLM is refused with `429` once the user's budget is spent, `Retry-After` telling when it
resets: [LLM budget](../technical/api-and-workers.md#a-paid-job-is-capped-by-the-users-budget).
`GET /api/v1/llm-budgets` tells beforehand the share of each budget used and when it resets.

## Follow a job

`GET /api/v1/jobs/{job_id}` gives its status, `pending` then `running`, and in the end `done` with its result or
`failed` with its error: a `code` to switch on (OpenAPI lists them), a `message` saying what to do, and `retry_at`, from
when posting it again may succeed, when known (the LLM budget). `GET /api/v1/jobs` lists them. A failed taste
build resumes from what it saved when queued again, a playlist starts over:
[Checkpoints](../system-design/checkpoints.md).

The reads (tracks, ratings, stats, the blacklist, the playlists, the taste profiles) answer at once: Swagger lists them.
`GET /api/v1/tracks` needs the `provider` (`spotify`) and pages with a cursor: send its `next_cursor` back for the
next page. `GET /api/v1/tracks/unrated` needs the `source` (`history` or `discovery`): rate the tracks of its page,
then ask the first page again, as a rated track leaves the list.

`PUT /api/v1/taste-profiles/{name}/default` chooses the taste profile that guides a discovery naming none; until then, it
is the user's first one. Deleting the default gives its place to the most recently created profile left.

`PUT /api/v1/playlists/{playlist_id}/verdict` says whether a discovery or an exploration is any good as a whole, `up`
or `down`, with an optional reason when it is down; `DELETE` takes it back.

No route tags the tracks with their genres, moods and languages: the worker does, on the user's LLM budget, when the
[scheduled enrichment](cli/commands/enrich.md#scheduled-enrichment) is on, or the operator, with
[`enrich tracks`](cli/commands/enrich.md#enrich-tracks). Until then, the tag filters of a history playlist match
nothing, and the tag stats are empty.
