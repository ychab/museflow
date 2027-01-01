# Shared rate limiting: GCRA

A limit counted by each process apart is a limit multiplied by the number of processes: they count in one shared
place, and one atomic step decides each hit.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or is refused</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "a", "name": "Worker A", "sub": "counts 100 per minute", "color": "teal"},
    {"id": "svc", "name": "Remote API", "sub": "100 per minute, for the whole app", "color": "amber"},
    {"id": "b", "name": "Worker B", "sub": "counts 100 per minute", "color": "indigo"}
  ],
  "steps": [
    {"phase": "Each process counts on its own"},
    {"from": "a", "to": "svc", "text": "60 calls: within its own count"},
    {"from": "b", "to": "svc", "text": "60 calls: within its own count"},
    {"from": "svc", "to": "b", "text": "<code>429 Too Many Requests</code>: 120 for the app", "style": "fail"},
    {"note": "b", "style": "refused", "text": "Retries at once, and meets another 429", "detail": "A remote API that keeps seeing too much may ban the app"},
    {"phase": "One shared count"},
    {"note": "a", "text": "Takes a hit in one shared store before each call; so does B"},
    {"from": "a", "to": "svc", "text": "Its calls, each in a slot of the shared budget"},
    {"from": "b", "to": "svc", "text": "Its calls, after A's: it waits for its slot"},
    {"note": "svc", "style": "done", "text": "100 per minute for the app, whatever the number of workers"}
  ]
}
</script>
</div>

A rate limit protects something scarce: a remote API's budget, a password from guessing, a mailbox from flooding.
Each process of an application counting on its own lets through the limit times the number of processes, and a
counter read then written lets through every request that read it before any wrote it. The limit must hold across
processes, and each hit must be decided in one step.

## The principle

- **Where the count lives**: in one store every process reaches, in memory as it is written on every request (Redis).
- **Atomic, not check-then-act**: a check followed by a hit lets every request sent at once pass the check. The read,
  the decision and the write are one operation: a script run whole, or a single command.
- **One clock**: the store's, as processes whose clocks differ would each see another window.
- **The algorithm** sets what a burst gets and what the store keeps:

| Algorithm | State per key | A burst |
|---|---|---|
| Fixed window | A counter per window | The whole budget at once, and twice the limit across a window's boundary |
| Sliding window | The hits of the period, or two windows weighted | Smoothed, for more state |
| Token bucket | Tokens left and the date of the last refill | Up to the bucket, then one token per interval |
| **GCRA** | One date | As a token bucket, from a single date: the wait before the next hit is exact |

- **GCRA**, the generic cell rate algorithm, keeps the **theoretical arrival time**: the date when the queue of hits
  will be empty. A hit adds one interval (the period over the hits allowed), and is allowed while the date stays
  within now plus the period. With 10 hits per 15 minutes, each hit adds 90 seconds:

| Hits in a row | Answer |
|---|---|
| 1 to 10 | Allowed: the date ends at most 15 minutes ahead |
| 11th | Refused, allowed again in 90 seconds: one hit comes back every interval |
| None for 15 minutes | The date is in the past: 10 hits allowed again |

- **Refuse or wait**: a server refuses with `429 Too Many Requests` and a `Retry-After`; a client of a remote API
  waits for its slot instead, as a refusal would only be met at the remote end.
- **Fail open or fail closed** when the store is down: go on unlimited, or refuse. A limit that guards a secret fails
  closed; one that only paces a remote API, which keeps its own limit, fails open.

## In MuseFlow

The API and the workers count against one Redis (#346, #347), through `RateLimiterPort`
([`ports/rate_limiter.py`](https://github.com/ychab/museflow/blob/main/museflow/application/ports/rate_limiter.py)).
Each key stores one date, and one Lua script decides
([`adapters/rate_limiter/`](https://github.com/ychab/museflow/tree/main/museflow/infrastructure/adapters/rate_limiter)).

```mermaid
flowchart TB
    H["hit: scope, subject, limit"] --> T["Read the key's date<br/>(empty queue: now)"]
    T --> N["Add one interval<br/>interval = period / hits"]
    N --> C{"Still within<br/>now + period?"}
    C -- yes --> A["Allowed: the date is saved<br/>expiring when the queue empties"]:::ok
    C -- no --> R["Refused, nothing saved<br/>back with the date it will be allowed"]:::fail

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

- **The port answers, the caller decides**: `hit` returns the date a refused hit will be allowed; `hit_all` takes a
  hit in several limits in one script, all or none; `reserve` takes the next slot even a later one, for a caller that
  waits; `refund` gives back a hit taken before the outcome was known; `postpone` refuses every hit for a delay a
  remote service asked for. The authentication refuses with a `429`, the Spotify calls wait for their slot.
- **One clock**: the script reads Redis's `TIME`. Redis runs one script at a time: two hits never read the same
  date.
- **No subject in clear**: a key is `<prefix>:rate_limit:<scope>:<sha256 of the subject>`, the subject being an email
  or an address. A key expires once its queue is empty: nothing to purge.
- **Redis unavailable** raises `RateLimiterUnavailableError`; each caller chooses whether it refuses or goes on.
- **One logical Redis**: several independent ones would each count apart. A deployment that cannot lose it makes it
  highly available (Sentinel, or a managed service); losing its keys in a failover only resets the limits.

### The authentication routes (#264)

```mermaid
flowchart TB
    L["POST /users/login"] --> H{"hit_all login:email_ip,<br/>login:email, login:ip"}
    H -- "one full" --> L429["429 + Retry-After<br/>nothing taken,<br/>no password hashed"]:::fail
    H -- "all taken" --> V{"Password right?<br/>(unknown email: no)"}
    V -- no --> L401["401<br/>the hits stay"]:::fail
    V -- yes --> G["refund the 3 hits"] --> L200["200 + token<br/>nothing counted"]:::ok

    R["POST /users/register,<br/>/users/password/reset<br/>or /users/me/email"] --> RH{"hit email:ip,<br/>then email:recipient"}
    RH -- refused --> R429["429 + Retry-After"]:::fail
    RH -- taken --> C["send the link or the notice<br/>202 either way"]

    P["PUT /users/me/password,<br/>POST /users/me/email,<br/>DELETE /users/me<br/>current_password"] --> PH{"hit account_change:user"}
    PH -- refused --> P429["429 + Retry-After<br/>no password hashed"]:::fail
    PH -- taken --> PV{"Current password right?"}
    PV -- no --> P403["403<br/>the hit stays"]:::fail
    PV -- yes --> PG["refund the hit"] --> P200["202 or 204, the change<br/>made or its link sent"]:::ok

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

| Key | Counts | Default (`MUSEFLOW_RATE_LIMIT_*`) | Stops |
|---|---|---|---|
| `museflow:rate_limit:login:email_ip:<sha256>` (the email and the address) | failed logins | 10 per 15 min | guessing one account's password from one address |
| `museflow:rate_limit:login:email:<sha256>` | failed logins | 100 per hour | a botnet guessing one account's password from many addresses |
| `museflow:rate_limit:login:ip:<sha256>` | failed logins | 30 per 15 min | one address trying a common password on many accounts |
| `museflow:rate_limit:login_google:ip:<sha256>` | every login with Google | 30 per 15 min | one address having the API call Google without end |
| `museflow:rate_limit:email:ip:<sha256>` | every registration, reset or email change | 5 per hour | one address sending emails to many others, bogus registrations bouncing |
| `museflow:rate_limit:email:recipient:<sha256>` | every registration, reset or email change | 3 per hour | flooding one mailbox from many addresses, through any route |
| `museflow:rate_limit:account_change:user:<sha256>` (the user id) | wrong current passwords | 5 per 15 min | whoever holds a stolen access token guessing the password to take the account over, or delete it |

- **Take first, give back on success.** Each login attempt takes a hit in its three limits before the password is
  hashed; a right password gives them back (`refund`, one interval off the date): a hit is atomic, a check followed by
  a hit would not be. The three are taken in one script, all or none, so a burst of refused attempts holds no room in
  the other limits and cannot refuse an attempt that has room (#382). Only failures count in the end, an unknown email
  as a wrong password, so the `429` reveals no account either.
- **A login with Google counts even when it succeeds**: no password is guessed there, the limit bounds the calls to
  Google.
- **10 per 15 minutes is a capacity, not a pace**: ten failures in ten seconds are all answered; the 11th waits 90
  seconds, then one attempt comes back every 90 seconds. A user who mistypes twice never waits.
- **The strict limit is per email and address**: someone failing on purpose fills their own budget, not the owner's,
  who logs in from another address. The limit per email alone is loose, against a botnet spread over many addresses.
- **The email counts lowercased**: otherwise each spelling of it would get its own budget.
- **An IPv6 address counts by its /64**: a provider hands a whole /64 to each subscriber, who could take a new address
  for each attempt.
- **The emails' limits are shared** by the routes that email a typed address: a mailbox gets a few emails an hour,
  whichever route sends them. The limit per client address is a guard of the routes, as the address is the
  request's; the limit per recipient is counted in the use case. The account change checks the current password in
  `verify_user_password`, which only the route calls: an admin changing a user from the CLI knows no password.
  Accepted risk: someone asking emails on purpose fills an address's budget, keeping its owner from registering or
  resetting their password for an hour; a stricter limit per recipient and client address, as the login's, would
  spare them.
- **Fail closed**: Redis down answers `503` on these routes, as unlimited attempts would open them to guessing.
- **The address comes from the proxy**: nginx sets `X-Forwarded-For` to the address it sees, replacing any the client
  sent, since uvicorn reads the leftmost one. Behind another load balancer, nginx needs its `real_ip` module to take
  the client's address from it, or every client shares the balancer's budget.
- **Accepted risk: a lockout of one account.** Someone failing on purpose 100 times an hour, from many addresses, fills
  the limit per email and keeps its owner out. A cookie per device that logged in before (OWASP's device cookies)
  would let the owner through; not worth it while the API serves a family.
- **A borrowed hit**: during the hash of a right password (about 100 ms), its hits are taken. An 11th attempt sent at
  that very moment is refused although the 10th succeeds.

### The Spotify calls (#268)

```mermaid
flowchart TB
    S["make_api_call<br/>(any process)"] --> H{"reserve provider:spotify<br/>within the max wait"}
    H -- "reserved" --> Z["sleep until the slot starts"] --> C["Call Spotify"]
    H -- "Redis down" --> C
    H -- "slot too late,<br/>nothing taken" --> X["ProviderRateLimitExceededError<br/>Spotify not called"]:::fail
    C -- 2xx --> OK["Answer"]:::ok
    C -- "429 + Retry-After" --> P["postpone: every process<br/>waits the Retry-After"] --> W2{"Within the max wait?"}
    W2 -- yes --> R["sleep, then retry"] --> H
    W2 -- no --> X

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

- **Spotify limits the application**, its client ID, not each user: the key is
  `museflow:rate_limit:provider:spotify:<sha256 of the client ID>`, one budget for the API, the CLI and every worker.
- **Paced before, told after**: a reservation before each call spreads them out (`SPOTIFY_RATE_LIMIT`, 100 per 30
  seconds); a `429` remains the truth, its `Retry-After` handed to every process by `postpone`, even when the one that
  got it gives up.
- **A slot reserved, not polled for** (#373): each call takes the next free slot in one Redis call and sleeps until it
  starts, so the waiters are served in the order they asked and the longest wait is known before sleeping. Polling
  with `hit` woke every waiter at the same date, one got the slot and the others asked again: about 4 Redis calls per
  Spotify call at a concurrency of 16, and a wait no cap bounded, each sleep being short.
- **Accepted risks of a reservation**: a slot whose call never comes (a task cancelled while it waits) is lost, never
  given back: fewer calls than the budget allows, never more. A `429` moves no slot already handed out: those calls
  meet it too, and their retry reserves after the pause.
- **The rate is measured**: Spotify doesn't publish it; 100 searches in 2 seconds met no `429`, 250 in a row met a
  few, all retried after their `Retry-After`.
- **After a pause, no burst**: `postpone` fills the queue to the brim, so the calls start again one interval apart.
- **Fail open**: Redis down, the calls go on as each process did before #268, their `429`s retried by the process
  that got them; Spotify's own limit still holds. The adapter then leaves the limiter alone for 30 seconds: an outage
  costs neither a timeout nor a warning per call.
- **Out of scope**: the token endpoint (`accounts.spotify.com`), few calls on another host.

### The OpenRouter calls: nothing to share (#374)

```mermaid
flowchart TB
    C["complete<br/>(any process)"] --> O["Call OpenRouter"]
    O -- 2xx --> OK["Answer"]:::ok
    O -- "429, or 402 in flight,<br/>+ Retry-After" --> W{"Within the max wait?"}
    W -- yes --> R["wait the Retry-After once,<br/>then retry"] --> O
    W -- no --> X["LLMRateLimitError<br/>the job stops"]:::fail
    O -- "402 / 403 budget spent<br/>(key cap, balance)" --> K["LLMCreditsExhaustedError<br/>ERROR log for the operator"]:::fail

    classDef fail stroke:#b42318,stroke-width:2px
    classDef ok stroke:#2f7d32,stroke-width:2px
```

All the workers share one OpenRouter key, yet no limiter guards it: measured, there is no rate to share.

- **Measured, not assumed**: 232 completions on 2026-12-01 (about $0.035) met no `429`, at 4, 16 and 32 calls in flight
  on a flash model (about 2,100 calls a minute) as at 4 on a preview model. Production sends a few: the LLM calls of a
  job run one after the other, so the calls in flight are at most the worker slots running a paid job.
- **OpenRouter has no request rate for paid models**: it spreads the load over the providers of a model, and falls
  back to another when one is full. A shared limiter would need a rate to enforce, and none is published.
- **What the key does share is money**: its credit cap, never reset, stops every user's paid jobs at once. The
  [budget](../technical/api-and-workers.md#a-paid-job-is-capped-by-the-users-budget) caps each user per period, not their sum
  over time; the client logs the spent key as an `ERROR` for the operator.
- **A `402` can be transient**: when the requests in flight would spend more than the credits left, OpenRouter refuses
  the next one with a `Retry-After`, waited as a `429`'s. Without it, the `402` is final, as OpenRouter documents.

## At a larger scale

- **A Redis cluster**: the keys of one script must sit in one slot, so the keys of a `hit_all` share a hash tag.
- **Local buckets, synced**: each process counts in memory and settles with the store now and then, fewer round
  trips for a limit that may overshoot a little.
- **Limits at the edge**: a gateway or the proxy (nginx's `limit_req`, a CDN's rules) refuses a flood before it
  reaches the application.
- **Quotas per plan**: each tenant's limits read from its subscription, and headers telling the client what is left
  (`RateLimit-Remaining`).

MuseFlow needs none of them yet: one Redis serves five users, and a hit is one script of microseconds.
