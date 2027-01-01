---
hide:
  - toc
---

# API authentication

The API authenticates its clients with a signed access token and a rotating refresh token, both tied to a session
(#282): their design, the login, the refresh and the logout are taught in
[Stateless tokens vs server sessions](../system-design/tokens-and-sessions.md#in-museflow). This page holds the routes
that change what logs in to an account: registration, Google, password, email, deletion, and the rotation of the
signing key.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="human"></i>Action of the user</span>
  <span><i class="fail"></i>Refused</span>
</div>

## Registration: the link proves the email (#391)

```mermaid
flowchart TB
    R["POST /users/register<br/>{email, locale}"] --> L{"hit email:ip<br/>and email:recipient"}
    L --> A{"Has the email<br/>an account?"}
    A -- no --> W{"May it<br/>register?"}
    W -- yes --> T["store the link's hash<br/>(replaces the previous one)"] --> M1["email: the link"]
    A -- yes --> M2["email: a notice<br/>to its owner"]
    W -- no --> M3["email to our own mailbox:<br/>a decoy"]
    M1 --> OK["202, the same answer"]
    M2 --> OK
    M3 --> OK
    OK -. "the owner opens the link" .-> C["POST /users/register/confirm<br/>{token, password}"]
    C --> D["delete the link (DELETE … RETURNING)"] --> U["create the account,<br/>open a session: 201"]
```

- **No account before the link is opened**, and the owner of the mailbox chooses the password then: nobody can create
  an account on someone else's address with a password of theirs (a pre-account takeover).
- **Each email in its recipient's language**: the link in the `locale` the registration sends, kept with it until the
  account is created; the notice in its owner's, which the registration must not choose.
- **One email whatever the address**: a link if it is free and may register, a notice to its owner if it is taken, a
  decoy to our own mailbox otherwise, as for a [password reset](#password-change-and-reset-392). The same work, the
  same `202`, the same `503` when the send fails: a registration reveals neither the accounts nor the list. Accepted
  risk: the branch of the link also writes it, about a millisecond the time of an email send hides.
- **Only listed addresses register** once `MUSEFLOW_REGISTRATION_ALLOWED_EMAILS` is set, as production must (unset, all
  do): each account brings its own LLM budget. An [email change](#email-change-through-a-link-393) checks the list
  too, or a listed user could move their account off it and register the first address again. Accepted risk: a link,
  of a registration or an email change, sent before its address left the list works until it expires.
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
- **The CLI creates accounts straight away** (`users create`), off the list too: the admin vouches for the address.

| Failure | Answer |
|---|---|
| The address was sent, or the client asked, too many emails (registrations and resets together) | `429` + `Retry-After` |
| The email could not be sent | `503`: ask again |
| The link is unknown, already used or expired | `400 “Invalid or expired link”`, one answer for all |
| The address got an account since the link was sent (the CLI) | `409`, which only its owner sees |

## Login with Google (#653)

An account is one email with one or two ways in: Google, a password, or both.

```mermaid
flowchart TB
    G["POST /users/login/google<br/>{code, code_verifier, nonce}"] --> X["exchange the code<br/>with Google"]
    X --> K{"Is its sub<br/>known?"}
    K -- yes --> OK["open a session: 200"]
    K -- no --> A{"Does Google host<br/>the address?"}
    A -- no --> R["403: register or<br/>log in by email"]
    A -- yes --> E{"Has the email<br/>an account?"}
    E -- yes --> L["link Google to it"] --> OK
    E -- no --> W{"May it<br/>register?"}
    W -- yes --> C["create the account,<br/>without a password"] --> OK
    W -- no --> N["403"]
```

- **The key is Google's `sub`**, never the email, which can change: once linked, the Google account logs in whatever its
  own email has become.
- **Google must host the address** (`email_verified`, with `@gmail.com` or the `hd` of a Google Workspace) to link an
  account or to open one. Google checked any other address once, and its owner may have changed since
  ([its guide](https://developers.google.com/identity/gsi/web/guides/verify-google-id-token)): the former one would
  enter the account, and stay linked to it after the real owner took it back with a password reset.
- **The client holds the login in progress**, the API nothing: the page draws a `state`, a `nonce` and a PKCE
  verifier, keeps them in its tab, and checks the `state` itself. A code stolen on the way, or planted in someone
  else's browser, is refused: it goes with the verifier of the browser that asked for it.
- **The signature of the ID token is not checked**: it comes from Google over HTTPS, in the answer to our own secret,
  never through the browser, which
  [Google accepts](https://developers.google.com/identity/openid-connect/openid-connect). Its `iss`, `aud`, `exp` and
  `nonce` are.
- **Only the email is asked** (`openid email`): no name, no picture. Google's tokens are dropped after the login.
- **No password yet**: the login by email answers as for an unknown address, in the same time. Changing the email or
  the password and deleting the account ask for the current password, so the user sets one first through the
  [reset link](#password-change-and-reset-392). `GET /users/me` tells it (`has_password`).
- **Changing the email unlinks the Google account**, linked for the former address. A thief who moved the account to
  their own Gmail would otherwise still enter after its owner took it back, and so would the administrator of a
  Workspace its user left. The next login with the Google account of the new address links it.

??? example "The login, step by step"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "google", "name": "Google", "sub": "accounts.google.com", "color": "green"},
        {"id": "web", "name": "Web client", "sub": "browser, app.example.com", "color": "amber"},
        {"id": "api", "name": "MuseFlow API", "sub": "FastAPI", "color": "teal"},
        {"id": "db", "name": "PostgreSQL", "sub": "users, identities", "color": "indigo"}
      ],
      "steps": [
        {"phase": "Start"},
        {"note": "web", "text": "Draws a <code>state</code>, a <code>nonce</code> and a PKCE verifier", "detail": "Kept in <code>sessionStorage</code>, which survives the round trip"},
        {"from": "web", "to": "google", "text": "Opens Google's page; the user picks an account", "style": "human", "detail": "<code>…/o/oauth2/v2/auth?client_id=…&amp;redirect_uri=…&amp;response_type=code&amp;scope=openid email&amp;state=…&amp;nonce=…&amp;code_challenge=…&amp;code_challenge_method=S256</code>"},
        {"from": "google", "to": "web", "text": "302 redirect, with the code and the state"},
        {"phase": "End"},
        {"note": "web", "style": "check", "text": "Checks that the state is its own", "detail": "Otherwise the login is someone else's: dropped"},
        {"from": "web", "to": "api", "text": "POST /api/v1/users/login/google", "detail": "<code>{\"code\", \"code_verifier\", \"nonce\", \"redirect_uri\", \"locale\"}</code>"},
        {"from": "api", "to": "google", "text": "POST /token", "detail": "The code, the verifier, the same redirect_uri, the client ID and secret"},
        {"from": "google", "to": "api", "text": "The ID token", "detail": "Refused code, wrong verifier: 400"},
        {"note": "api", "style": "check", "text": "Checks <code>iss</code>, <code>aud</code>, <code>exp</code> and <code>nonce</code>"},
        {"from": "api", "to": "db", "text": "Finds the identity, links it or creates the account", "detail": "One transaction"},
        {"from": "api", "to": "web", "text": "200, the tokens of a new session"}
      ]
    }
    </script>
    </div>

| Failure | Answer |
|---|---|
| Google refuses the code, or its ID token is for another login | `400`: start the login again |
| Google does not host the address | `403`: register or log in by email |
| The address is off the list, or the account inactive | `403`, which only the owner of the Google account sees |
| The account was opened by another request meanwhile | `409`: a new try logs in |
| The server has no `GOOGLE_CLIENT_ID` | `409`, with a code of its own: no try will work, the client hides the button |
| The client tried too many times | `429` + `Retry-After` |
| Google can't be reached, or refuses our own settings | `503`, the reason in the logs |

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
    A -- no --> W{"May it<br/>register?"}
    W -- yes --> T["store the link's hash, with the account<br/>(replaces its previous one)"] --> M1["email to the new address:<br/>the link"]
    A -- yes --> M2["email to the new address:<br/>a notice to its owner"]
    W -- no --> M3["email to our own mailbox:<br/>a decoy"]
    M1 --> OK["202, the same answer"]
    M2 --> OK
    M3 --> OK
    OK -. "the owner opens the link,<br/>on any device" .-> C["POST /users/me/email/confirm<br/>{token}, no login"]
    C --> U["the email changes,<br/>the sessions go on: 204"]
    U -. "after the commit, at best" .-> N["email to the former address:<br/>the email changed"]
```

- **The address is the account's only once its owner opened the link**: nobody can move an account to an address
  that isn't theirs, and no route answers differently for a taken one.
- **The same rules as the registration's**: one email whatever the address, a decoy for one off the list, a secret
  of 256 bits in the fragment (`/email/confirm#token=…`), used once, valid `MUSEFLOW_EMAIL_CHANGE_LINK_EXPIRE_HOURS`.
  The current password is checked first, under its own limit (see
  [below](#changing-the-password-or-the-email-deleting-the-account)).
- **One live link per account**: a new request replaces it, whatever its address. Two accounts asking the same
  address each get theirs; the first to open it takes the address, the other gets a `409` that only the owner of
  that mailbox sees.
- **The confirmation needs no login**: the link often opens on another device. It needs no rate limit either, as a
  wrong secret costs one indexed query.
- **The former address is told**, without the new one, which whoever reads that mailbox may no longer own. A notice
  is sent at best: a failed send is logged, the change stands.
- **A new password ends a pending change**, from the route, a reset or the CLI: whoever knew the former password may
  have asked it. The confirmation deletes a pending reset link of the former address too, which would otherwise open
  the account of whoever registers that address next, and [unlinks the Google account](#login-with-google-653).
- **An inactive account changes nothing**: its request is refused as any other, and an account deactivated since its
  link was sent gets a `403` at the confirmation.
- **The CLI changes the email straight away** (`users update --email`): the admin vouches for the address. It ends a
  pending change and the reset link of the former address, and unlinks the Google account too.

| Failure | Answer |
|---|---|
| The current password is wrong | `403`, the hit of `account_change:user` stays |
| The address was sent, or the client asked, too many emails | `429` + `Retry-After` |
| The link or the notice could not be sent | `503`: ask again |
| The link is unknown, already used, expired, or its account is gone | `400 “Invalid or expired link”`, one answer for all |
| The account was deactivated since the link was sent | `403`, the link used up |
| The address got an account since the link was sent | `409`, which only its owner sees, the link used up |
| The notice to the former address could not be sent | a warning in the logs: the email changed all the same |

## Changing the password or the email, deleting the account

`PUT /api/v1/users/me/password` and `POST /api/v1/users/me/email` ask for the current password: an access token
alone, stolen from a device, must not change what logs in to the account. A new password ends the user's other
sessions in the same transaction; the one asking stays logged in. `PATCH /api/v1/users/me` changes the locale
and the client settings without the current password: they guard no access, so they end no session and no pending
link.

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

## Rotating the signing key

The key changes without logging anyone out (#282), as the [provider token key](../system-design/hash-sign-encrypt.md#rotating-the-key-286)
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
