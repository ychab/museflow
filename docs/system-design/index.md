# System design

The principles of system design, each taught through the MuseFlow code that applies it: a concept is easier to
remember anchored in code than read in the abstract. Every page answers in the same four parts: **the problem**, in
general terms; **the principle**, with the words the industry uses; **in MuseFlow**, with links to the code and the
pull requests; **at a larger scale**, what would change with many more users or data.

```mermaid
flowchart TB
    subgraph STRUCT["Structure"]
        PORTS["Ports and adapters"]
    end
    PORTS -->|"the database,<br/>behind a port"| UOW

    subgraph DB["One database, several writers"]
        UOW["Short transactions<br/>and the unit of work"]
        IDEM["Idempotent writes"]
        CAS["Compare-and-swap"]
        LEASE["Leases and<br/>fencing tokens"]
        WQ["A work queue<br/>in the database"]
    end
    UOW -->|"no lock held<br/>across a remote call"| LEASE
    IDEM -->|"the claim:<br/>ON CONFLICT … WHERE"| LEASE
    CAS -->|"each write: where<br/>the token is still its own"| LEASE
    WQ -->|"SKIP LOCKED, then<br/>a lease on the row"| LEASE

    subgraph LONG["Long work and failures"]
        RETRY["Retries"]
        CKPT["Checkpoints"]
    end
    subgraph DIST["Distributed work"]
        SPLIT["Splitting the API<br/>from long work"]
        MQ["Message queues"]
        OUTBOX["Transactional outbox"]
        RATE["Shared rate limiting"]
        TRACE["Distributed tracing"]
    end
    RETRY -->|"a replay must be safe"| IDEM
    CKPT -->|"a block per step"| UOW
    CKPT -->|"a try that died:<br/>its lease taken over"| LEASE
    SPLIT -->|"the job, a message"| MQ
    MQ -->|"at-least-once:<br/>an idempotent task"| IDEM
    MQ -->|"the job started<br/>once"| CAS
    MQ -->|"redelivered:<br/>the job resumes"| CKPT
    WQ -->|"the state in the row,<br/>not a message"| MQ
    OUTBOX -->|"the job and its message:<br/>one commit"| UOW
    OUTBOX -->|"the relay publishes"| MQ
    OUTBOX -->|"published twice:<br/>the duplicate dropped"| IDEM
    OUTBOX -->|"a single relay,<br/>or a lease each"| LEASE
    TRACE -->|"the traceparent,<br/>saved with the job"| OUTBOX
    RATE -->|"a 429's Retry-After,<br/>shared by every process"| RETRY

    subgraph API["The API and identity"]
        KEYSET["Keyset pagination"]
        TOKENS["Stateless tokens<br/>vs server sessions"]
        BIND["Binding a flow<br/>to its user"]
        HSE["Hash, sign,<br/>encrypt"]
    end
    BIND -->|"ended with<br/>the Bearer token"| TOKENS
    TOKENS -->|"signed, and<br/>hashed"| HSE
    TOKENS -->|"a refresh token<br/>used once"| CAS
    HSE -->|"a deterministic cipher:<br/>the token refresh"| CAS
```

| Principle | In MuseFlow | Pull requests |
|---|---|---|
| [Ports and adapters](ports-and-adapters.md) | Every vendor behind a port the application defines, built once per process by the wiring | [#49](https://github.com/ychab/museflow/pull/49), [#63](https://github.com/ychab/museflow/pull/63) |
| [Short transactions and the unit of work](unit-of-work.md) | Every use case, one `async with uow:` block per step | [#46](https://github.com/ychab/museflow/pull/46) |
| [Idempotent writes](idempotent-writes.md) | The history import, the LLM usage, the OAuth tokens | [#245](https://github.com/ychab/museflow/pull/245) |
| [Compare-and-swap](compare-and-swap.md) | The Spotify token refresh, the API refresh token, the start of a job | [#244](https://github.com/ychab/museflow/pull/244) |
| [Leases and fencing tokens](leases-and-fencing-tokens.md) | One taste profile build at a time | [#246](https://github.com/ychab/museflow/pull/246) |
| [A work queue in the database](work-queue-in-the-database.md) | The scheduled enrichment: two runs never pay the same track | [#484](https://github.com/ychab/museflow/pull/484) |
| [Retries](retries.md) | The HTTP adapters, `@self_heal`, the enrichment's circuit breaker, the Celery tasks | [#56](https://github.com/ychab/museflow/pull/56), [#296](https://github.com/ychab/museflow/pull/296), [#442](https://github.com/ychab/museflow/pull/442) |
| [Checkpoints and resumable work](checkpoints.md) | The history import, the enrichment, the taste build, the playlists | [#314](https://github.com/ychab/museflow/pull/314), [#322](https://github.com/ychab/museflow/pull/322), [#324](https://github.com/ychab/museflow/pull/324), [#326](https://github.com/ychab/museflow/pull/326) |
| [Splitting the API from long work](api-and-long-work.md) | The jobs table and its polling, two queues, the sweep | [#298](https://github.com/ychab/museflow/pull/298), [#303](https://github.com/ychab/museflow/pull/303), [#296](https://github.com/ychab/museflow/pull/296), [#379](https://github.com/ychab/museflow/pull/379) |
| [Message queues](message-queues.md) | At-least-once delivery to idempotent tasks, prefetch 1, consumer timeouts, a dead-letter queue | [#296](https://github.com/ychab/museflow/pull/296), [#298](https://github.com/ychab/museflow/pull/298), [#442](https://github.com/ychab/museflow/pull/442) |
| [Transactional outbox](transactional-outbox.md) | The jobs table, published by the relay | [#298](https://github.com/ychab/museflow/pull/298) |
| [Shared rate limiting: GCRA](rate-limiting.md) | One Redis for the API and the workers: the authentication routes, the Spotify calls | [#347](https://github.com/ychab/museflow/pull/347), [#349](https://github.com/ychab/museflow/pull/349), [#367](https://github.com/ychab/museflow/pull/367), [#389](https://github.com/ychab/museflow/pull/389) |
| [Distributed tracing](distributed-tracing.md) | One trace from the API through the relay to the worker, OpenTelemetry | [#412](https://github.com/ychab/museflow/pull/412) |
| [Keyset pagination](keyset-pagination.md) | The tracks, paged by name then ID | [#381](https://github.com/ychab/museflow/pull/381) |
| [Stateless tokens vs server sessions](tokens-and-sessions.md) | A signed access token, a refresh token used once, a session read at each request | [#358](https://github.com/ychab/museflow/pull/358) |
| [Binding a flow to its user](flow-binding.md) | The OAuth state stored with its user, the flow ended with their Bearer token | [#278](https://github.com/ychab/museflow/pull/278) |
| [Hash, sign, encrypt](hash-sign-encrypt.md) | Argon2 for the passwords, SHA-256 for the random tokens, a signed JWT, the Spotify tokens encrypted with AES-SIV | [#287](https://github.com/ychab/museflow/pull/287), [#288](https://github.com/ychab/museflow/pull/288), [#355](https://github.com/ychab/museflow/pull/355) |

The section holds its seventeen pages: a principle MuseFlow comes to apply gets its own, in the same four parts, and the
technical pages link to it rather than explain it again.
