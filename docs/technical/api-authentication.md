---
hide:
  - toc
---

# API authentication

The API authenticates its clients with two tokens (#282). An **access token**, a JWT the API signs, goes with every
request and lives 15 minutes. A **refresh token** renews it: it names a **session**, one row per login on a device,
and changes at each use. Ending a session (a logout, a stolen token detected) ends its tokens at the next request,
whatever their `exp`. The Bearer token is also what ties an [OAuth flow](oauth-flows.md) to the user who started it.

```mermaid
flowchart TB
    LOGIN["POST /users/login, or a link:<br/>/register/confirm, /password/reset/confirm"] -->|opens| SESSION[("museflow_user_session<br/>one row per device<br/>hashes of the current<br/>and previous refresh tokens")]
    SESSION -->|issues| PAIR["access token: JWT {sub, sid}, 15 min<br/>refresh token: sid.secret"]
    PAIR -->|"Bearer, every request"| CHECK{"signature, exp,<br/>session still there?"}
    CHECK -->|yes| OK["200"]
    CHECK -->|"session gone"| ENDED["401 “Session has ended”"]
    PAIR -->|"access token expired"| REFRESH["POST /users/token/refresh<br/>the refresh token, once"]
    REFRESH -->|"swaps the hash (compare-and-swap)<br/>30 more days"| SESSION
    REFRESH -->|"the previous token: a copy exists"| DELETE["the session is deleted"]
    LOGOUT["POST /users/logout"] --> DELETE
    PASSWORD["PUT /users/me/password<br/>a new password"] -->|"the other sessions"| DELETE
    RESET["POST /users/password/reset/confirm<br/>a forgotten password"] -->|"every session"| DELETE
    DELETE -.->|ends| SESSION
```

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="human"></i>Action of the user</span>
  <span><i class="attacker"></i>Attacker</span>
  <span><i class="fail"></i>Refused</span>
</div>

## Registration: the link proves the email (#391)

```mermaid
flowchart TB
    R["POST /users/register<br/>{email}"] --> L{"hit email:ip<br/>and email:recipient"}
    L --> A{"Has the email<br/>an account?"}
    A -- no --> T["store the link's hash<br/>(replaces the previous one)"] --> M1["email: the link"]
    A -- yes --> M2["email: a notice<br/>to its owner"]
    M1 --> OK["202, the same answer"]
    M2 --> OK
    OK -. "the owner opens the link" .-> C["POST /users/register/confirm<br/>{token, password}"]
    C --> D["delete the link (DELETE … RETURNING)"] --> U["create the account,<br/>open a session: 201"]
```

- **No account before the link is opened**, and the owner of the mailbox chooses the password then: nobody can create
  an account on someone else's address with a password of theirs (a pre-account takeover).
- **One email whatever the address**: a link if it is free, a notice to its owner if it is taken. The same work, the
  same `202`, the same `503` when the send fails: a registration reveals no account. Accepted risk: the free branch
  also writes the link, about a millisecond the time of an email send hides.
- **A link is a random secret** of 256 bits, stored as its SHA-256 like a refresh token. It opens once (`DELETE …
  RETURNING`, so of two clicks only one creates the account), for `MUSEFLOW_REGISTRATION_LINK_EXPIRE_HOURS`; a new
  registration replaces it, and the sweep deletes it once expired, with the address of a registration never
  confirmed.
- **The secret travels in the link's fragment** (`/register/confirm#token=…`), which the browser sends to no server: in
  the query, it would reach the web client's access logs and the `Referer` of what its page loads, while the link
  stays valid until the password is chosen. The web client's page should send `Referrer-Policy: no-referrer` all the
  same.
- **The link is deleted before the password is hashed**: a wrong one costs one indexed query, never the slow hash, so
  the confirmation needs no rate limit.
- **The email is sent in the request**, after the commit, with no task nor retry: when it fails, the user asks again
  and the new link replaces the one never sent.
- **The emails are plain text**: there is no web client of our own nor a brand to dress an HTML email with, and the
  audience is a few people, as Spotify caps a development app at a handful of accounts. A product open to the public
  would send an HTML version along with the text.
- **A deployment needs an SMTP relay** (a mailbox's, or a sending service's): with an address of its own domain, its
  SPF, DKIM and DMARC records keep the emails out of spam. Development sends them to Mailpit (`make up`).
- **The CLI creates accounts straight away** (`users create`): the admin vouches for the address.

| Failure | Answer |
|---|---|
| The address was sent, or the client asked, too many emails (registrations and resets together) | `429` + `Retry-After` |
| The email could not be sent | `503`: ask again |
| The link is unknown, already used or expired | `400 “Invalid or expired link”`, one answer for all |
| The address got an account since the link was sent (the CLI) | `409`, which only its owner sees |

## Password: change and reset (#392)

```mermaid
flowchart TB
    P["PUT /users/me/password<br/>{current_password, new_password}"] --> PS["204: the other sessions end,<br/>a pending reset link too"]
    R["POST /users/password/reset<br/>{email}"] --> L{"hit email:ip<br/>and email:recipient"}
    L --> A{"Has the email<br/>an account?"}
    A -- yes --> T["email to the address:<br/>the link (60 min)"]
    A -- no --> N["email to our own mailbox:<br/>a decoy"]
    T --> OK["202, the same answer"]
    N --> OK
    OK -. "the owner opens the link" .-> C["POST /users/password/reset/confirm<br/>{token, new_password}"]
    C --> CS["every session ends,<br/>a new one opens: 200"]
    PS -. "after the commit, at best" .-> M["email: the password changed"]
    CS -.-> M
```

The change needs the current password, as the email's (see
[below](#changing-the-password-or-the-email-deleting-the-account)); the reset needs the mailbox.

- **The same rules as the registration's link**: one email whatever the address, a secret of 256 bits in the
  fragment, used once, deleted before the password is hashed, so the confirmation needs no rate limit.
- **A decoy for an address with no account**, rather than nothing: sending nothing would answer faster, and the
  `503` of a failed send would come for the accounts only; a simulated delay can't match a real send. The decoy goes
  to a mailbox of our own (`SMTP_DECOY_RECIPIENT`, by default the sender's address, which must then be a real
  mailbox), not to the address typed: it may not exist, and a bounce weighs on the reputation of the sender. Nor does
  it hold the address typed: our mailbox would collect the addresses of strangers. Accepted risk: many clients typing
  new addresses fill that mailbox, 5 decoys an hour each.
- **The link lives an hour** (`MUSEFLOW_PASSWORD_RESET_LINK_EXPIRE_MINUTES`), against a day for a registration: it
  hands the account over to whoever reads it, and the user waits for it.
- **The account is found by the link's address**: a link sent before the account was deleted, or before its email
  changed, opens nothing.
- **Every session ends**, whoever knew the former password, and the owner is logged in again: they just chose it.
- **An inactive account gets its link too**, as a third answer would reveal it: its confirmation changes the
  password but opens no session, as the login.

| Failure | Answer |
|---|---|
| The address was sent, or the client asked, too many emails | `429` + `Retry-After` |
| The link or the decoy could not be sent | `503`: ask again |
| The link is unknown, already used, expired, or its account is gone | `400 “Invalid or expired link”`, one answer for all |
| The account is inactive | `403`, which only the owner of the mailbox sees |
| The notice “your password changed” could not be sent | a warning in the logs: the password changed all the same |

## Email: change through a link (#393)

```mermaid
flowchart TB
    E["POST /users/me/email<br/>{new_email, current_password}"] --> L{"hit email:ip,<br/>current password right?<br/>hit email:recipient"}
    L --> A{"Has the new email<br/>an account?"}
    A -- no --> T["store the link's hash, with the account<br/>(replaces its previous one)"] --> M1["email to the new address:<br/>the link"]
    A -- yes --> M2["email to the new address:<br/>a notice to its owner"]
    M1 --> OK["202, the same answer"]
    M2 --> OK
    OK -. "the owner opens the link,<br/>on any device" .-> C["POST /users/me/email/confirm<br/>{token}, no login"]
    C --> U["the email changes,<br/>the sessions go on: 204"]
    U -. "after the commit, at best" .-> N["email to the former address:<br/>the email changed"]
```

- **The address is the account's only once its owner opened the link**: nobody can move an account to an address
  that isn't theirs, and no route answers differently for a taken one.
- **The same rules as the other links**: one email whatever the address, a secret of 256 bits in the fragment
  (`/email/confirm#token=…`), used once, valid `MUSEFLOW_EMAIL_CHANGE_LINK_EXPIRE_HOURS`. The current password is
  checked first, under its own limit (see [below](#changing-the-password-or-the-email-deleting-the-account)).
- **One live link per account**: a new request replaces it, whatever its address. Two accounts asking the same
  address each get theirs; the first to open it takes the address, the other gets a `409` that only the owner of
  that mailbox sees.
- **The confirmation needs no login**: the link often opens on another device. It needs no rate limit either, as a
  wrong secret costs one indexed query.
- **The former address is told**, without the new one, which whoever reads that mailbox may no longer own. A notice
  is sent at best: a failed send is logged, the change stands.
- **A new password ends a pending change**, from the route, a reset or the CLI: whoever knew the former password may
  have asked it. The confirmation deletes a pending reset link of the former address too, which would otherwise open
  the account of whoever registers that address next.
- **An inactive account changes nothing**: its request is refused as any other, and an account deactivated since its
  link was sent gets a `403` at the confirmation.
- **The CLI changes the email straight away** (`users update --email`): the admin vouches for the address. It ends a
  pending change and the reset link of the former address too.

| Failure | Answer |
|---|---|
| The current password is wrong | `403`, the hit of `account_change:user` stays |
| The address was sent, or the client asked, too many emails | `429` + `Retry-After` |
| The link or the notice could not be sent | `503`: ask again |
| The link is unknown, already used, expired, or its account is gone | `400 “Invalid or expired link”`, one answer for all |
| The account was deactivated since the link was sent | `403`, the link used up |
| The address got an account since the link was sent | `409`, which only its owner sees, the link used up |
| The notice to the former address could not be sent | a warning in the logs: the email changed all the same |

## Login, then every request

`POST /api/v1/users/register/confirm` ends like the login (steps 3 to 6): it opens a session straight away.

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "storage", "name": "Client storage", "sub": "sessionStorage, Keychain…", "color": "grey"},
    {"id": "client", "name": "Client", "sub": "web or mobile app", "color": "amber"},
    {"id": "api", "name": "MuseFlow API", "sub": "FastAPI", "color": "teal"},
    {"id": "db", "name": "PostgreSQL", "sub": "users, sessions", "color": "indigo"}
  ],
  "steps": [
    {"phase": "Login"},
    {"from": "client", "to": "api", "text": "POST /api/v1/users/login", "style": "human", "detail": "Form <code>username=&lt;email&gt;&amp;password=…</code>, typed by the user"},
    {"note": "api", "style": "check", "text": "Checks the password against its Argon2 hash", "detail": "Unknown email: a dummy hash is checked all the same, to answer in the same time. 401 “Invalid credentials” in both cases, 403 for an inactive account."},
    {"from": "api", "to": "db", "text": "Deletes the user's expired sessions, inserts session S1", "detail": "Its row holds the SHA-256 of a random secret and <code>expires_at</code>, 30 days ahead"},
    {"note": "api", "style": "check", "text": "Signs a JWT (HS256, <code>MUSEFLOW_JWT_SIGNING_KEY</code>)", "detail": "<code>{\"sub\": &lt;user id&gt;, \"sid\": S1, \"iat\": now, \"exp\": +15 min}</code>, the key named by the <code>kid</code> header"},
    {"from": "api", "to": "client", "text": "200 <code>{\"user\": …, \"access_token\": \"eyJ…\", \"refresh_token\": \"S1.secret\", \"expires_in\": 900}</code>"},
    {"from": "client", "to": "storage", "text": "Keeps both tokens", "detail": "The API stores neither: only the hash of the secret"},
    {"phase": "Every request"},
    {"from": "storage", "to": "client", "text": "Reads the access token back"},
    {"from": "client", "to": "api", "text": "GET /api/v1/users/me (or any protected route)", "detail": "<code>Authorization: Bearer eyJ…</code>"},
    {"note": "api", "style": "check", "text": "<code>get_access_token_claims</code> checks the signature and <code>exp</code>", "detail": "With the key its <code>kid</code> names. Unknown key, wrong signature or no <code>sid</code>: 401 “Could not validate credentials”. Expired: 401 “Token has expired”."},
    {"from": "api", "to": "db", "text": "Reads session S1 joined to its user, in one query", "detail": "S1 gone or expired: 401 “Session has ended”. User deactivated: 403."},
    {"from": "api", "to": "client", "text": "200, the answer for that user"}
  ]
}
</script>
</div>

- **Accepted risk: the login form bounds neither field.** It is FastAPI's: Starlette caps each field at 1 MB,
  Argon2 verifies such a password in the time of a short one (about 55 ms, measured), and the attempt is counted by
  the [rate limit](../system-design/rate-limiting.md#the-authentication-routes-264) before. A form of ours would bound them, for a cost
  the measure did not justify.

## Refresh: each token used once

The client sends its refresh token when the access token expires, and gets a new pair: the session stays, its refresh
token changes, and its expiry moves 30 days ahead. A session in use never expires; one nobody refreshes for 30 days
ends. The swap of the stored hash is a [compare-and-swap](../system-design/compare-and-swap.md): of two refreshes
with one token, only one wins.

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "client", "name": "Client", "sub": "the user's device", "color": "amber"},
    {"id": "thief", "name": "Attacker", "sub": "holds a copy of R1", "color": "fail"},
    {"id": "api", "name": "MuseFlow API", "sub": "FastAPI", "color": "teal"},
    {"id": "db", "name": "PostgreSQL", "sub": "sessions", "color": "indigo"}
  ],
  "steps": [
    {"phase": "Normal rotation"},
    {"from": "client", "to": "api", "text": "POST /api/v1/users/token/refresh <code>{\"refresh_token\": \"S1.R1\"}</code>", "detail": "Its access token expired"},
    {"from": "api", "to": "db", "text": "<code>UPDATE S1 SET hash = h(R2), expires_at = +30 days WHERE hash = h(R1)</code>", "detail": "A compare-and-swap: of two refreshes with R1, only one updates the row"},
    {"from": "api", "to": "client", "text": "200 <code>{\"access_token\": …, \"refresh_token\": \"S1.R2\", \"expires_in\": 900}</code>", "detail": "R1 is used: it matches no row any more"},
    {"phase": "A copy of R1 is replayed"},
    {"from": "thief", "to": "api", "text": "POST /api/v1/users/token/refresh <code>{\"refresh_token\": \"S1.R1\"}</code>", "style": "attacker"},
    {"from": "api", "to": "db", "text": "The compare-and-swap updates no row; S1 is live, h(R1) is its previous hash"},
    {"note": "api", "style": "refused", "text": "The token just replaced, on a live session: a copy exists", "detail": "WARNING logged with the session and user ids. The API can't tell which side is the thief."},
    {"from": "api", "to": "db", "text": "Deletes session S1", "style": "fail"},
    {"from": "api", "to": "thief", "text": "401 “Invalid refresh token: log in again”", "style": "fail"},
    {"from": "client", "to": "api", "text": "Its next request, or refresh with R2"},
    {"from": "api", "to": "client", "text": "401: the user logs in again, the thief can't", "style": "fail"}
  ]
}
</script>
</div>

- **Two refreshes at once count as a copy.** Two tabs sending the same refresh token: one wins, the other ends the
  session. The client contract: refresh once at a time (behind a lock), and keep only the latest refresh token. A
  grace window accepting the previous token would need its answer stored, and would open the same window to a thief.
- **The other refusals end nothing.** A malformed or forged token, one older than the previous, an unknown or expired
  session, an inactive user: the same 401, nothing deleted, as none is evidence of a copy. The session id is no secret
  (it is in every access token): ending a session on any wrong secret would let anyone log a user out. An expired
  session goes at its user's next login.
- **Refresh tokens are not signed.** The secret is 32 random bytes; the database keeps its SHA-256, which a copy of the
  table can't turn back into a token. No salt nor slow hash: unlike a password, there is nothing to guess. A change of
  the signing key leaves them valid.

## Logout

`POST /api/v1/users/logout`, with the Bearer token, deletes the session it names and answers 204. Its access token is
refused from the next request, its refresh token at once; the user's other sessions (other devices) are untouched.

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "phone", "name": "Phone", "sub": "session S1", "color": "amber"},
    {"id": "laptop", "name": "Laptop", "sub": "session S2", "color": "green"},
    {"id": "api", "name": "MuseFlow API", "sub": "FastAPI", "color": "teal"},
    {"id": "db", "name": "PostgreSQL", "sub": "sessions", "color": "indigo"}
  ],
  "steps": [
    {"from": "phone", "to": "api", "text": "POST /api/v1/users/logout, Bearer of S1", "style": "human"},
    {"from": "api", "to": "db", "text": "Deletes session S1"},
    {"from": "api", "to": "phone", "text": "204", "detail": "The client drops its tokens"},
    {"from": "phone", "to": "api", "text": "A request with the access token of S1, 5 minutes later"},
    {"from": "api", "to": "phone", "text": "401 “Session has ended”", "style": "fail", "detail": "Its <code>exp</code> is still ahead: the session is checked at each request"},
    {"from": "laptop", "to": "api", "text": "A request with the access token of S2"},
    {"from": "api", "to": "laptop", "text": "200", "detail": "S2 is another session"}
  ]
}
</script>
</div>

## Changing the password or the email, deleting the account

`PUT /api/v1/users/me/password` and `POST /api/v1/users/me/email` ask for the current password: an access token
alone, stolen from a device, must not change what logs in to the account. A new password ends the user's other
sessions in the same transaction; the one asking stays logged in.

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "phone", "name": "Phone", "sub": "session S1", "color": "amber"},
    {"id": "laptop", "name": "Laptop", "sub": "session S2", "color": "green"},
    {"id": "api", "name": "MuseFlow API", "sub": "FastAPI", "color": "teal"},
    {"id": "redis", "name": "Redis", "sub": "rate limits", "color": "grey"},
    {"id": "db", "name": "PostgreSQL", "sub": "users, sessions", "color": "indigo"}
  ],
  "steps": [
    {"from": "phone", "to": "api", "text": "PUT /api/v1/users/me/password, Bearer of S1", "style": "human", "detail": "<code>{\"current_password\": \"old…\", \"new_password\": \"new…\"}</code>, typed by the user"},
    {"from": "api", "to": "redis", "text": "Takes a hit of <code>account_change:user</code>", "detail": "Full: 429 with Retry-After, no password hashed"},
    {"note": "api", "style": "check", "text": "Checks the current password against its Argon2 hash", "detail": "Wrong: 403 “Current password is wrong”, the hit stays. Not a 401: the access token is valid, and a client would take a 401 for an ended session."},
    {"from": "api", "to": "redis", "text": "Gives the hit back: only failures count"},
    {"from": "api", "to": "db", "text": "Stores the new hash, deletes every session of the user but S1", "detail": "One transaction: no moment with the new password and the old sessions"},
    {"from": "api", "to": "phone", "text": "204", "detail": "S1 goes on: its tokens stay valid. The mailbox then gets “Your MuseFlow password changed”; a failed send is only logged, as the password changed all the same"},
    {"from": "laptop", "to": "api", "text": "A request, or a refresh, of S2"},
    {"from": "api", "to": "laptop", "text": "401: the laptop logs in again, with the new password", "style": "fail"}
  ]
}
</script>
</div>

- **The email changes nothing to the sessions**: it needs the current password all the same, as it is what a reset
  of the password would go through, and then the new mailbox ([above](#email-change-through-a-link-393)).
- **Wrong current passwords are limited per user**: 5 per 15 minutes, as the login's failures (see
  [the authentication routes](../system-design/rate-limiting.md#the-authentication-routes-264)). Whoever holds a stolen access
  token gets a few guesses, not a brute force.
- **Deleting the account asks for it too**: `DELETE /api/v1/users/me` with `{"current_password": "…"}` in a JSON body
  (a query string would land in the access logs), under the same limit. The sessions go with the user.
- **A new password deletes a pending reset link**, in the same transaction: someone who read it would take the
  account back.
- **A new password is told to the mailbox**, from the route, a reset or the CLI: should someone else have changed it,
  the owner learns it and resets it. A notice is sent at best: a failed send is logged, the change stands.
- **The CLI asks for no password**: `museflow users update` is an admin's, run on the server. A new password set
  there ends every session of the user, none kept.

## What the tokens hold

A JWT is three base64 parts joined by dots: a header, the claims, a signature. Anyone can read the claims; only the
signature needs `MUSEFLOW_JWT_SIGNING_KEY`.

```text
{"alg": "HS256", "typ": "JWT", "kid": "9c41e0b27fd35a68"}
{"sub": "3f2c…-the-user-id", "sid": "8a1d…-the-session-id", "iat": 1795300000, "exp": 1795300900}
HMAC-SHA256(header.claims, MUSEFLOW_JWT_SIGNING_KEY)
```

The refresh token is `<session id>.<secret>`: the id finds the row, the secret proves the token is the current one.

- **The signature prevents forgery.** Changing `sub` or `sid` to become someone else breaks the signature, and
  computing a new one needs the signing key. That is why an attacker can't make another user's Bearer token (see
  [the #101 attack](oauth-flows.md#the-attack-the-flow-prevents-101)).
- **The session makes it revocable.** A signature alone keeps a token valid until its `exp`: the session read at each
  request (one indexed query, joined to the user the API reads anyway) lets a logout or a stolen token end it at once.
- **The `kid` names the key.** Computed by the API from the key (an HMAC of a fixed text, keyed by it), never
  configured, and telling nothing about it: the API verifies a token with the key it names, and refuses one that names
  none of its keys.
- **A token without `sid`** (issued before the sessions) is refused: its client logs in once.
- **Current limits.** A stolen access token works until its `exp` (15 minutes) unless its session ends first; a stolen
  refresh token is caught only when one of the two holders refreshes after the other. A new password ends both.

## Rotating the signing key

The key changes without logging anyone out (#282), as the [provider token key](token-encryption.md#rotating-the-key)
does: the current key signs, the former ones only verify.

1. Move the current key to the fallbacks and set a new one (`openssl rand -hex 32`), then restart the API:
   ```bash
   MUSEFLOW_JWT_SIGNING_KEY=<new key>
   MUSEFLOW_JWT_SIGNING_KEY_FALLBACKS=["<former key>"]
   ```
   New tokens name the new key; the ones the former key signed stay valid until their `exp`.
2. Once `MUSEFLOW_JWT_EXPIRE_MINUTES` have passed, no valid token names the former key: drop the fallback and restart.

A key that leaked is dropped at once instead, without the fallback step: every access token it signed is refused, and
their clients refresh: the refresh tokens don't depend on the key, so nobody logs in again.
