# Hash, sign, encrypt

Three operations on a secret, for three needs: compare it without keeping it, prove who issued a content, or keep a
content only its key can read again.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="attacker"></i>Attacker</span>
  <span><i class="fail"></i>Fails, or leaks</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "app", "name": "App", "sub": "holds the keys", "color": "teal"},
    {"id": "db", "name": "Database", "sub": "and its backups", "color": "grey"},
    {"id": "reader", "name": "Reader of a dump", "sub": "a leaked backup", "color": "fail"}
  ],
  "steps": [
    {"phase": "Every secret stored as it came"},
    {"from": "app", "to": "db", "text": "A password, a provider's token, in clear"},
    {"from": "reader", "to": "db", "text": "Reads the dump", "style": "attacker"},
    {"note": "reader", "style": "refused", "text": "Logs in as each user, calls the provider in their name", "detail": "Nothing else needed: what is stored is what works"},
    {"phase": "Each secret as its use needs"},
    {"from": "app", "to": "db", "text": "The password's hash; the token encrypted with a key the database doesn't hold"},
    {"from": "reader", "to": "db", "text": "Reads the dump", "style": "attacker"},
    {"note": "reader", "style": "check", "text": "A hash turns back into nothing; the bytes are useless without the key"},
    {"from": "app", "to": "db", "text": "Hashes a typed password and compares; decrypts the token with its key"},
    {"note": "app", "style": "done", "text": "The app does its work; the dump gives nothing away"}
  ]
}
</script>
</div>

An application keeps secrets: the passwords it checks, the tokens it issues, the tokens another service gave it. A
database leaks more often than a server is taken over: a backup left readable, a dump copied for a test, a read-only
access shared. What it holds in clear, whoever reads it can use. Each secret needs one operation, chosen by what the
application must still do with it.

## The principle

| | What it does | Reversible? | Typical use |
|---|---|---|---|
| **Hash** | A fixed-size fingerprint | No: it can only be computed again and compared | Passwords, tokens the server only compares |
| **Sign** | Proves who issued a content and that nobody changed it; the content stays readable | Nothing to reverse | Tokens the server issues and reads back (a JWT), webhooks |
| **Encrypt** | Makes a content unreadable without the key | Yes, with the key | Secrets the server must use again: another service's tokens |

- **A password needs a slow hash, and a salt.** People choose guessable passwords: a fast hash lets a leaked table
  be tested against billions of guesses a second, and the same password gives the same hash everywhere. A
  **password hash** (Argon2, bcrypt, scrypt) is slow on purpose and salted. A random secret of 256 bits has nothing
  to guess: a fast hash (SHA-256) is enough.
- **A signature with one key** (**HMAC**) is checked with the key that made it: only its holder verifies. An
  **asymmetric signature** (RSA, Ed25519) is made with a private key and checked with a public one: anyone verifies,
  only one signs.
- **Authenticated encryption** (**AEAD**) refuses bytes that were altered, instead of decrypting them into garbage.
  Its **associated data** binds a ciphertext to a context (a row, a column): bytes copied elsewhere fail too.
- **One key per job**: the signing key and the encryption key apart, so that a leak or a change of one leaves the
  other alone.
- **Key rotation**: the current key writes, the former ones only read, until nothing they wrote remains. A **key
  id** (`kid`) in what was written names the key, so the reader tries the right one first.

**Determinism** (the same input always gives the same output) is another axis: SHA-256 is, Argon2 is not (random
salt); AES-SIV is, AES-GCM and Fernet are not (random nonce). MuseFlow needs it for its
encryption: see [the refresh](#refresh-a-deterministic-cipher).

## In MuseFlow

```mermaid
flowchart TB
    PW["Passwords"] -->|"Argon2: slow, salted"| HASH["Hash"]
    RT["API refresh tokens,<br/>links sent by email"] -->|"SHA-256: 256 random bits"| HASH
    JWT["API access tokens"] -->|"HMAC-SHA256,<br/>the JWT signing key"| SIGN["Sign"]
    PT["Spotify tokens"] -->|"AES-SIV,<br/>the provider token key"| ENC["Encrypt"]
```

### Hash: passwords and random tokens

- **Passwords** are hashed with Argon2, in a bounded thread pool so that its slowness doesn't block the event loop
  ([#355](https://github.com/ychab/museflow/pull/355)).
- **The API refresh tokens and the links sent by email are hashed, not signed.** Their secret is 32 random bytes;
  the database keeps its SHA-256, which a copy of the table can't turn back into a token. No salt nor slow hash:
  unlike a password, there is nothing to guess. A change of the signing key leaves them valid.

### Sign: the access token

The API signs its JWT with `MUSEFLOW_JWT_SIGNING_KEY` (HMAC-SHA256): what it holds and why a signature stops a forged
token, in [Stateless tokens vs server sessions](tokens-and-sessions.md#what-the-tokens-hold); the rotation of the key,
in [API authentication](../technical/api-authentication.md#rotating-the-signing-key).

### Encrypt: the provider tokens (#250)

MuseFlow keeps each user's Spotify access and refresh token in `museflow_provider_auth_token`, to call Spotify on
their behalf. The database holds them encrypted ([#287](https://github.com/ychab/museflow/pull/287)): a dump, a backup
or a `psql` session shows bytes, not a token. The repository encrypts them right before the SQL and decrypts them right
after: the use cases, the Spotify session and `provider info --show-tokens` still see the token in clear.

- **AES-SIV** (RFC 5297, `cryptography`), behind `TokenCipherPort` (`AesSivTokenCipher`). The wiring builds it from
  `MUSEFLOW_PROVIDER_TOKEN_ENCRYPTION_KEY`, any secret of 32+ characters that HKDF-SHA256 turns into the 64 bytes
  AES-256-SIV takes. It is distinct from the JWT signing key: each key has one job, and changing one leaves the other
  alone. During a [rotation](#rotating-the-key-286), the former keys (`MUSEFLOW_PROVIDER_TOKEN_ENCRYPTION_KEY_FALLBACKS`)
  still decrypt; only the current key encrypts.
- **Authenticated, and bound to its row.** Each token is encrypted with a context, `user_id:provider:column`, that the
  ciphertext authenticates: bytes copied to another user, provider or column, altered, or encrypted with another key
  fail to decrypt instead of giving a wrong token.
- **Stored as `BYTEA`**, with no length limit: a 320-character Spotify access token takes 336 bytes (16 of them the
  SIV tag). Spotify sets the length of its tokens and lengthened them before; `String(512)` would hold the base64 of
  SIV (448 characters) but not Fernet's (524).

#### Save: `provider connect`

??? example "A save, step by step"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "cli", "name": "CLI / use case", "sub": "provider connect", "color": "teal"},
        {"id": "repo", "name": "Repository", "sub": "OAuthProviderTokenSQLRepository", "color": "indigo"},
        {"id": "cipher", "name": "Cipher", "sub": "TokenCipherPort (AES-SIV)", "color": "amber"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_provider_auth_token", "color": "grey"},
        {"id": "spotify", "name": "Spotify", "sub": "accounts.spotify.com", "color": "green"}
      ],
      "steps": [
        {"phase": "Code exchange"},
        {"from": "cli", "to": "spotify", "text": "POST /api/token (code)"},
        {"from": "spotify", "to": "cli", "text": "access_token, refresh_token, expires_in", "detail": "In clear, in memory only"},
        {"phase": "Save"},
        {"from": "cli", "to": "repo", "text": "<code>auth_tokens.upsert(user, spotify, token_in)</code>", "detail": "token_in in clear, as before #250"},
        {"from": "repo", "to": "cipher", "text": "<code>encrypt(access, context)</code>, then <code>encrypt(refresh, context)</code>", "detail": "context = user_id:provider:column"},
        {"from": "cipher", "to": "repo", "text": "Encrypted bytes", "detail": "The 16-byte SIV tag, then the encrypted token"},
        {"from": "repo", "to": "db", "text": "<code>INSERT … ON CONFLICT DO UPDATE … RETURNING</code>", "detail": "token_access, token_refresh: encrypted BYTEA"},
        {"note": "db", "style": "done", "text": "The database holds unreadable bytes only", "detail": "No dump, backup or psql session shows a token"},
        {"from": "db", "to": "repo", "text": "The returned row (encrypted)"},
        {"from": "repo", "to": "cipher", "text": "<code>decrypt(…)</code> of both columns"},
        {"from": "repo", "to": "cli", "text": "<code>OAuthProviderUserToken</code> in clear"}
      ]
    }
    </script>
    </div>

#### Read: `provider info --show-tokens`, a Spotify session

Tokens are decrypted only when read. The SIV tag authenticates the bytes: a row that fails it is never returned as a
wrong token.

??? example "A read, step by step"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "cli", "name": "CLI / use case", "sub": "get_provider_token", "color": "teal"},
        {"id": "repo", "name": "Repository", "sub": "OAuthProviderTokenSQLRepository", "color": "indigo"},
        {"id": "cipher", "name": "Cipher", "sub": "TokenCipherPort (AES-SIV)", "color": "amber"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_provider_auth_token", "color": "grey"}
      ],
      "steps": [
        {"from": "cli", "to": "repo", "text": "<code>auth_tokens.get(user, spotify)</code>"},
        {"from": "repo", "to": "db", "text": "<code>SELECT … WHERE user_id = … AND provider = …</code>"},
        {"from": "db", "to": "repo", "text": "The encrypted row"},
        {"from": "repo", "to": "cipher", "text": "<code>decrypt(bytes, context)</code>", "detail": "The context of the save: user_id:provider:column"},
        {"note": "cipher", "style": "check", "text": "Tries the current key, then each fallback key", "detail": "A wrong key fails the tag check: it never gives a wrong token"},
        {"from": "cipher", "to": "repo", "text": "No key fits, or the row was altered: <code>TokenDecryptionError</code>", "style": "fail", "detail": "Logged as a warning and read as no token: the user reconnects with <code>provider connect</code>"},
        {"from": "repo", "to": "cli", "text": "<code>OAuthProviderUserToken</code> in clear"},
        {"note": "cli", "style": "done", "text": "Masked by default, in clear with <code>--show-tokens</code> after a confirmation", "detail": "No log holds a token, encrypted or not"}
      ]
    }
    </script>
    </div>

#### Refresh: a deterministic cipher

A refresh saves the new token only if the row still holds the access token the session read, a
[compare-and-swap](compare-and-swap.md#the-spotify-token-refresh-244) (#244). With a random nonce, the same
token encrypts to different bytes each time, and that condition would never hold: every refresh would think another
session won. SIV is deterministic: the repository encrypts the expected token with the same context, and PostgreSQL
compares bytes. During a rotation the stored token may still be under a former key, so the expected token is
encrypted with each key and the condition becomes `token_access IN (…)`: still one statement.

What determinism reveals: two equal tokens in one context would give equal bytes. Spotify tokens are random and the
context differs on every row, so nothing can be learnt from it.

#### What it protects against, and what it doesn't

- **Protected:** whoever reads the database without the key: a dump or a backup that leaks, a shared database, a
  read-only SQL access. `make db-dump` writes encrypted tokens.
- **Not protected:** whoever reads both the database and the application's environment (the key sits next to the
  database credentials), or runs code in the application. Keeping the key elsewhere (a secrets manager, a KMS) would
  be the next step for a hosted service.

#### Rotating the key (#286)

A key is rotated without anyone reconnecting ([#288](https://github.com/ychab/museflow/pull/288)), as Django rotates
its `SECRET_KEY` with `SECRET_KEY_FALLBACKS` and Python's `MultiFernet` keeps several keys. The current key encrypts, the former ones only decrypt, until
[`museflow provider reencrypt-tokens`](../user-guide/cli/commands/provider.md#provider-reencrypt-tokens) encrypts
every token again with the new one; the procedure, step by step, is in that command's guide.

??? example "The tokens encrypted again, step by step"

    <div class="seq">
    <script type="application/json">
    {
      "lanes": [
        {"id": "cli", "name": "CLI / use case", "sub": "provider reencrypt-tokens", "color": "teal"},
        {"id": "repo", "name": "Repository", "sub": "bulk_reencrypt", "color": "indigo"},
        {"id": "cipher", "name": "Cipher", "sub": "new key + fallbacks", "color": "amber"},
        {"id": "db", "name": "PostgreSQL", "sub": "museflow_provider_auth_token", "color": "grey"}
      ],
      "steps": [
        {"phase": "One short transaction, no remote call"},
        {"from": "cli", "to": "repo", "text": "<code>auth_tokens.bulk_reencrypt()</code>"},
        {"from": "repo", "to": "db", "text": "<code>SELECT … FOR UPDATE</code>", "detail": "Every token, of every user: a refresh of one of them waits for the commit instead of being overwritten"},
        {"phase": "For each token"},
        {"from": "repo", "to": "cipher", "text": "Decrypts with whichever key wrote it, encrypts with the new key"},
        {"from": "cipher", "to": "repo", "text": "No key fits: skipped, with a warning", "style": "fail", "detail": "Dropping a key changes nothing for it: its user reconnects"},
        {"note": "repo", "style": "check", "text": "Same bytes as stored: already under the new key, skipped"},
        {"from": "repo", "to": "db", "text": "<code>UPDATE … SET token_access, token_refresh WHERE id = …</code>"},
        {"phase": "Commit"},
        {"from": "repo", "to": "cli", "text": "The number of tokens encrypted again"},
        {"note": "cli", "style": "done", "text": "The fallback key can go"}
      ]
    }
    </script>
    </div>

#### Known limits

- **The rotation is manual**: three steps and two restarts, and nothing checks that the command ran before a fallback
  is dropped. A token still under a dropped key reads as no token, with a warning, and its user reconnects.
- **A lost key loses the tokens**, not the rest of the data: reconnecting is enough.

## At a larger scale

- **A key management service** (KMS) or a secrets manager keeps the key off the application's host: the key is
  fetched at start, or never leaves the service, which encrypts on request.
- **Envelope encryption**: each record, or each tenant, gets its own data key, itself encrypted by a master key the
  KMS holds. Rotating the master key re-encrypts a few data keys, not every row.
- **Automatic rotation**, on a schedule, with the re-encryption run as a background job and checked before a former
  key goes.
- **Asymmetric signatures** let other services verify the tokens without the key that signs them
  ([Stateless tokens vs server sessions](tokens-and-sessions.md#at-a-larger-scale)).

MuseFlow needs none of them yet: one server holds its keys next to its database credentials, a handful of rows are
encrypted, and a rotation by hand takes a minute.
