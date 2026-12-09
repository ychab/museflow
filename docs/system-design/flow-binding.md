# Binding a flow to its user

A flow of several requests ends only for whoever started it: each request after the first proves it belongs to that
flow, as a credential the browser sends on its own proves nothing.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="human"></i>Action of the user</span>
  <span><i class="attacker"></i>Action of an attacker</span>
  <span><i class="fail"></i>Fails, or wrongly accepted</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "evil", "name": "Attacker's page", "sub": "evil.example", "color": "fail"},
    {"id": "browser", "name": "Victim's browser", "sub": "logged in to the app", "color": "amber"},
    {"id": "app", "name": "App", "sub": "app.example", "color": "teal"}
  ],
  "steps": [
    {"phase": "A cookie, sent by the browser on its own"},
    {"from": "browser", "to": "app", "text": "Logs in: the app sets a session cookie", "style": "human"},
    {"from": "browser", "to": "evil", "text": "Opens a page of the attacker's", "style": "human", "detail": "A link in an email, an ad, a forum post"},
    {"from": "evil", "to": "browser", "text": "Its hidden form posts to <code>app.example/transfer</code>", "style": "attacker"},
    {"from": "browser", "to": "app", "text": "POST /transfer, the session cookie added by the browser", "style": "fail"},
    {"note": "app", "style": "refused", "text": "A valid session: the app obeys", "detail": "The victim never asked for it"},
    {"phase": "A secret the attacker's page can't read"},
    {"from": "app", "to": "browser", "text": "Its own forms carry a random token, tied to the session"},
    {"from": "evil", "to": "browser", "text": "The same hidden form", "style": "attacker"},
    {"from": "browser", "to": "app", "text": "POST /transfer: the cookie, but no token"},
    {"from": "app", "to": "browser", "text": "403", "style": "fail"},
    {"note": "app", "style": "done", "text": "Only a request from the app's own pages carries the token"}
  ]
}
</script>
</div>

A browser adds a site's cookies to every request it sends there, whichever page sends it. A page of an attacker's
can then make the victim's browser send a request the victim never meant, with the victim's credentials: a
**cross-site request forgery** (CSRF). A flow of several steps has the same weakness: a step a stranger can send in
someone else's name, or hand to someone else, ends a flow its sender never started.

## The principle

A credential the browser adds on its own is **ambient**: it proves which browser sent a request, not which page
meant it. The app acts on the victim's authority for the attacker: a **confused deputy**. The defence binds each
request to the flow, or the page, that started it, with something an outsider can neither read nor guess.

| Defence | What it binds | How |
|---|---|---|
| **Synchronizer token** | A form to the session | A random token in the app's own forms, checked against the session |
| **Double-submit cookie** | A request to the browser that got the cookie | The same random value in a cookie and in the request; another site can't read the cookie |
| **`SameSite` cookies** | A cookie to its own site | The browser leaves it out of a request another site starts (`Lax`: out of a cross-site `POST`) |
| **`Origin` check** | A request to the app's own pages | The browser sets the header; a page can't forge it |
| **No ambient credential** | Nothing for a page to ride | The client's code adds the token (`Authorization: Bearer …`); the browser never does |

**OAuth** sends the browser away to the provider and back: the return is a step anyone can forge. Its defences:

- **The `state`** is a random value the client sends out and checks on the return, stored with whoever started the
  flow: a return carrying another flow's `state` is refused. It is a CSRF token for the redirect.
- **PKCE** (Proof Key for Code Exchange, RFC 7636) binds the **authorisation code** to whoever started the flow: a
  hash of a secret goes out, the secret itself comes with the exchange, so a code caught on the way is useless.
- **The client secret** binds the exchange to the application: a code alone gets no token without it, for a
  **confidential client**, one that runs on a server.

## In MuseFlow

```mermaid
flowchart TB
    START["POST /spotify/connect<br/>Bearer of user U"] --> STATE[("a state, single use,<br/>stored with user U")]
    STATE --> CONSENT["Spotify: the consent,<br/>a redirect to the client"]
    CONSENT --> END["POST /spotify/connect/complete<br/>Bearer of user V, the code, the state"]
    END --> CHECK{"state issued<br/>to V?"}
    CHECK -->|"yes: V is U"| OK["Spotify tokens stored for U"]
    CHECK -->|no| REFUSED["400 “Invalid or expired state”,<br/>the state spent"]
```

The OAuth flow is bound twice (#101, [#278](https://github.com/ychab/museflow/pull/278)): the state is stored with
the user who started the flow, and the flow ends at `POST /connect/complete` with that user's Bearer token, never on a
callback the provider's redirect reaches on its own
([`consume_oauth_state`](https://github.com/ychab/museflow/blob/main/museflow/application/use_cases/provider_oauth_state_consume.py)).
The CLI binds it the same way, to the user of its `--email` ([OAuth flows](../technical/oauth-flows.md#cli)).

No cookie authenticates a request to the API: the client adds the Bearer token itself
([Stateless tokens vs server sessions](tokens-and-sessions.md)), so a request another site starts carries none, and
CSRF has nothing to ride. The API is a confidential client: the code is exchanged with the client secret, which only
the API holds.

### The attack the flow prevents (#101)

Mallory wants to drive Alice's Spotify from his own MuseFlow account. He starts a flow with **his** Bearer token, then
gets Alice to open the authorisation link. Alice agrees with her Spotify account.

**Before**: the API's `GET /callback`, unauthenticated, trusted the state alone.

??? example "Before, step by step"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "mallory", "name": "Mallory", "sub": "the attacker", "color": "fail"},
        {"id": "alice", "name": "Alice's browser", "sub": "the victim", "color": "amber"},
        {"id": "spotify", "name": "Spotify", "sub": "accounts.spotify.com", "color": "green"},
        {"id": "api", "name": "MuseFlow API", "sub": "FastAPI", "color": "teal"},
        {"id": "db", "name": "PostgreSQL", "sub": "states and tokens", "color": "indigo"}
      ],
      "steps": [
        {"from": "mallory", "to": "api", "text": "GET /connect with <strong>his</strong> Bearer", "style": "attacker"},
        {"from": "api", "to": "db", "text": "State issued to Mallory: <code>state_M</code>"},
        {"from": "mallory", "to": "alice", "text": "Sends Alice the authorisation link", "style": "attacker", "detail": "by email, a message, a booby-trapped page"},
        {"from": "alice", "to": "spotify", "text": "Alice agrees with <strong>her</strong> Spotify account", "style": "human"},
        {"from": "spotify", "to": "api", "text": "Alice's browser follows the redirect to the API", "detail": "<code>GET /api/v1/spotify/callback?code=C_alice&amp;state=state_M</code>, no Bearer"},
        {"from": "api", "to": "db", "text": "<code>state_M</code> → user Mallory", "detail": "The state alone picks the account"},
        {"from": "api", "to": "spotify", "text": "Exchanges <code>C_alice</code> for Alice's tokens"},
        {"from": "api", "to": "db", "text": "Alice's Spotify tokens stored <strong>on Mallory's account</strong>", "style": "fail"},
        {"note": "mallory", "style": "refused", "text": "Mallory edits Alice's playlists and playback from MuseFlow"}
      ]
    }
    </script>
    </div>

**Now**: the flow ends at `POST /connect/complete`, with the Bearer token.

??? example "Now, step by step"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "mallory", "name": "Mallory", "sub": "the attacker", "color": "fail"},
        {"id": "alice", "name": "Alice's browser", "sub": "the victim", "color": "amber"},
        {"id": "spotify", "name": "Spotify", "sub": "accounts.spotify.com", "color": "green"},
        {"id": "api", "name": "MuseFlow API", "sub": "FastAPI", "color": "teal"},
        {"id": "db", "name": "PostgreSQL", "sub": "states and tokens", "color": "indigo"}
      ],
      "steps": [
        {"from": "mallory", "to": "api", "text": "POST /connect with <strong>his</strong> Bearer", "style": "attacker"},
        {"from": "api", "to": "db", "text": "State issued to Mallory: <code>state_M</code>"},
        {"from": "mallory", "to": "alice", "text": "Sends Alice the authorisation link", "style": "attacker"},
        {"from": "alice", "to": "spotify", "text": "Alice agrees with her Spotify account", "style": "human"},
        {"from": "spotify", "to": "alice", "text": "Redirect to the web client, in Alice's browser", "detail": "<code>app.example.com/spotify/callback?code=C_alice&amp;state=state_M</code>"},
        {"from": "alice", "to": "api", "text": "POST /connect/complete with <strong>Alice's</strong> Bearer", "detail": "If Alice isn't logged in to MuseFlow, the client has no Bearer to send at all"},
        {"from": "api", "to": "db", "text": "Consumes <code>state_M</code>: issued to Mallory, not Alice"},
        {"from": "api", "to": "alice", "text": "400 “Invalid or expired state”", "style": "fail"},
        {"note": "mallory", "style": "check", "text": "No token stored, for Alice or Mallory. The code never went through Mallory."}
      ]
    }
    </script>
    </div>

A state only proves that someone started a flow, not that the person ending it is the same. The Bearer token makes that
link, and it works from a web page as from an app, unlike a cookie.

### The other bindings

- **A link sent by email** is bound to what asked for it: an email change to the account that asked, a password reset
  to the account of its address, which a link sent before the address changed no longer opens
  ([API authentication](../technical/api-authentication.md#email-change-through-a-link-393)).
- **A mobile redirect caught by another app** gets a code and a state issued to the user: without that user's Bearer
  token, the API refuses them ([OAuth flows](../technical/oauth-flows.md#mobile-client)).

## At a larger scale

- **PKCE for every client**: OAuth 2.1 requires it, confidential clients included, as it guards the code where the
  secret can't (a public client, a secret that leaked).
- **A backend for frontend** (BFF): a web client keeps no token at all; a server of its own holds them and gives the
  browser a session cookie, `SameSite`, with a CSRF token.
- **OpenID Connect's `nonce`** binds an ID token to the login that asked for it, as the `state` binds the redirect.
- **Pushed authorization requests** (PAR, RFC 9126): the client sends the flow's parameters to the provider
  directly, and the browser carries only a reference to them, which nobody can alter on the way.

MuseFlow needs none of them yet: the API is a confidential client that ends every flow itself, with the Bearer token
of the user who started it, and no cookie authenticates its clients.
