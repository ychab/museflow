# Stateless tokens vs server sessions

A signed token proves who sent a request without a lookup, but can't be taken back; a session can be ended at once,
for a read per request: which one a request carries decides how a logout works.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="human"></i>Action of the user</span>
  <span><i class="attacker"></i>Attacker</span>
  <span><i class="fail"></i>Refused, or wrongly accepted</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "client", "name": "Client", "sub": "or whoever copied its token", "color": "amber"},
    {"id": "api", "name": "API", "color": "teal"},
    {"id": "store", "name": "Session store", "sub": "a table, a cache", "color": "grey"}
  ],
  "steps": [
    {"phase": "A self-contained token"},
    {"from": "api", "to": "client", "text": "At login: a signed token, valid one hour", "detail": "It holds the user and its expiry: the API checks it with its key alone"},
    {"from": "client", "to": "api", "text": "Logs out", "style": "human"},
    {"note": "api", "style": "refused", "text": "Nothing to delete: the API stored nothing"},
    {"from": "client", "to": "api", "text": "A copy of the token, replayed 10 minutes later", "style": "attacker"},
    {"from": "api", "to": "client", "text": "200: the signature and the expiry hold", "style": "fail", "detail": "The token works until it expires, whatever happened since"},
    {"phase": "A server session"},
    {"from": "api", "to": "store", "text": "At login: stores session S1, hands its id over"},
    {"from": "client", "to": "api", "text": "Logs out", "style": "human"},
    {"from": "api", "to": "store", "text": "Deletes S1"},
    {"from": "client", "to": "api", "text": "A copy of the id, replayed", "style": "attacker"},
    {"from": "api", "to": "store", "text": "Reads S1: gone"},
    {"from": "api", "to": "client", "text": "401", "style": "fail"},
    {"note": "api", "style": "done", "text": "Ended at once, for a read per request"}
  ]
}
</script>
</div>

A request has to prove who sends it, and a login has to end when the user logs out, changes their password, or loses
a device. A token that holds its own proof needs no lookup, so nothing on the server can end it before it expires; a
token that names a record on the server ends with the record, but every request reads it.

## The principle

A **bearer token** authenticates whoever holds it, like cash: the request carries it in `Authorization: Bearer …`.
It is either **opaque**, a random id of a **server session**, or **self-contained**, its claims signed by the server
(a **JWT**, JSON Web Token): see [Hash, sign, encrypt](../technical/token-encryption.md#hash-sign-encrypt) for what a signature proves.

| Approach | What each request checks | Ending a login | Cost |
|---|---|---|---|
| **Server session**, an opaque id | The id, read in a store | Delete the row: at once | A read per request, in a store every instance reaches |
| **Self-contained token** (JWT) | The signature and the expiry, nothing stored | Not before the expiry, or through a **denylist** read per request | A stolen token works until it expires |
| **Short access token + refresh token** | The access token's signature; the store at each refresh only | At the next refresh: within the access token's life | Two tokens, and a refresh flow in every client |

- **Revocation** is what a self-contained token gives up: a denylist brings it back, and with it the read per
  request the token was meant to save.
- **Refresh token rotation**: each refresh returns a new refresh token, and the former one stops working. **Reuse
  detection** follows: a former token sent again means a copy exists, and the session ends.
- **Token introspection** (RFC 7662) lets a service ask the issuer whether an opaque token is still live: a session
  read, over HTTP.

## In MuseFlow

MuseFlow takes the third approach and reads the session at each request all the same
([#358](https://github.com/ychab/museflow/pull/358)): a logout or a stolen token ends the access token at once, not
after 15 minutes. The JWT then saves little: the session is read in the query that reads the user, which the API
needs anyway. What it keeps is a forged or expired token refused without any query, and claims a client can read.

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

### Login, then every request

`POST /api/v1/users/register/confirm` and the confirmation of a password reset end like the login (steps 3 to 6): they
open a session straight away ([API authentication](../technical/api-authentication.md)).

??? example "The login, then a request, step by step"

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
  the [rate limit](rate-limiting.md#the-authentication-routes-264) before. A form of ours would bound them, for a cost
  the measure did not justify.

### Refresh: each token used once

The client sends its refresh token when the access token expires, and gets a new pair: the session stays, its refresh
token changes, and its expiry moves 30 days ahead. A session in use never expires; one nobody refreshes for 30 days
ends. The swap of the stored hash is a [compare-and-swap](compare-and-swap.md): of two refreshes
with one token, only one wins.

??? example "A refresh, then a copy replayed, step by step"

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

### Logout

`POST /api/v1/users/logout`, with the Bearer token, deletes the session it names and answers 204. Its access token is
refused from the next request, its refresh token at once; the user's other sessions (other devices) are untouched.

??? example "A logout, step by step"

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

### What the tokens hold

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
  [the #101 attack](../technical/oauth-flows.md#the-attack-the-flow-prevents-101)).
- **The session makes it revocable.** A signature alone keeps a token valid until its `exp`: the session read at each
  request (one indexed query, joined to the user the API reads anyway) lets a logout or a stolen token end it at once.
- **The `kid` names the key.** Computed by the API from the key (an HMAC of a fixed text, keyed by it), never
  configured, and telling nothing about it: the API verifies a token with the key it names, and refuses one that names
  none of its keys.
- **A token without `sid`** (issued before the sessions) is refused: its client logs in once.
- **Current limits.** A stolen access token works until its `exp` (15 minutes) unless its session ends first; a stolen
  refresh token is caught only when one of the two holders refreshes after the other. A new password ends both.

## At a larger scale

- **Sessions in a cache** (Redis) in front of the database, or a denylist of ended sessions pushed to every instance,
  once a read per request weighs.
- **Asymmetric signatures** (RS256, EdDSA): the issuer signs with a private key and publishes the public ones
  (**JWKS**), so other services verify tokens without holding a secret that could sign.
- **An identity provider** (OpenID Connect: Keycloak, Auth0, Cognito) issues the tokens for many applications, with
  single sign-on and its own sessions.
- **Sender-constrained tokens** (DPoP, mutual TLS) bind a token to a key the client holds: a copy is useless alone.

MuseFlow needs none of them yet: one API verifies its own tokens, and one indexed read per request is nothing for a
few users.
