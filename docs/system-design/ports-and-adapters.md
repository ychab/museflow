# Ports and adapters

The business code names what it needs from the outside world in its own words, and each vendor is plugged in behind
that name: changing a vendor, or testing without one, leaves the business code alone.

<div class="seq-legend">
  <span><i></i>Call between programs</span>
  <span><i class="fail"></i>Fails, or costs</span>
</div>

## The problem

<div class="seq">
<script type="application/json">
{
  "lanes": [
    {"id": "test", "name": "A test", "sub": "or a second vendor", "color": "teal"},
    {"id": "logic", "name": "Business logic", "sub": "builds a playlist", "color": "indigo"},
    {"id": "vendor", "name": "Vendor API", "sub": "a music or LLM service", "color": "amber"}
  ],
  "steps": [
    {"phase": "The logic calls the vendor's client itself"},
    {"from": "test", "to": "logic", "text": "Runs the rule it checks"},
    {"from": "logic", "to": "vendor", "text": "A real HTTP call, in the vendor's JSON", "style": "fail", "detail": "Slow, paid, down sometimes: the test fails for a reason the rule doesn't have"},
    {"note": "logic", "style": "refused", "text": "A second vendor means rewriting the logic", "detail": "Its format, its errors and its retries are spread through the rule"},
    {"phase": "The logic calls a port it defines"},
    {"from": "test", "to": "logic", "text": "Runs the rule, with a fake adapter behind the port"},
    {"note": "logic", "style": "check", "text": "Asks the port for artists, in its own words", "detail": "No HTTP, no JSON: a method and the business's types"},
    {"note": "vendor", "text": "Reached by the real adapter only, in production"},
    {"note": "logic", "style": "done", "text": "A new vendor is a new adapter: the logic doesn't change"}
  ]
}
</script>
</div>

Business logic that calls a vendor's client itself takes on the vendor's shape: its JSON, its errors, its retries.
A test of the rule then needs the vendor up, paid and reachable, and a second vendor means rewriting the rule. The
outside world changes for its own reasons, and fails on its own schedule: the code that holds the rules should not.

## The principle

**Ports and adapters**, or the **hexagonal architecture** (Alistair Cockburn): the application defines a **port**,
an interface in its own terms (*give me tracks by this artist*), and the infrastructure provides an **adapter** that
implements it for one vendor. The application owns the port; the adapter depends on the application, never the
reverse: the **dependency rule**.

- **Driving and driven sides.** A **driving** adapter calls the application (a CLI, an HTTP route, a queue
  consumer); a **driven** adapter is called by it, through a port (a database, a remote API, a mailbox).
- **The composition root** builds the adapters and hands them to the application, once per process: the only place
  that knows which adapter sits behind each port.
- **A test** plugs a fake or a mock behind the port, and the business rule runs without any I/O.

| Style | Where the dependencies point | What it adds |
|---|---|---|
| **Layered** (n-tier) | Down: presentation → business → data | Simple; the business depends on the database layer |
| **Ports and adapters** | Inward: the adapters on the application | The business depends on nothing outside; any number of entrypoints and vendors |
| **Onion, clean architecture** | Inward, through named rings: entities, use cases, adapters | The same rule, with the inside split in domain and application |

The cost is indirection: an interface and a class where one function would do, and a mapping at each border. It pays
when the outside changes or must be faked; for a script with one vendor and no test, it is ceremony.

## In MuseFlow

```mermaid
flowchart TB
    subgraph INFRA["infrastructure (implements ports, owns every framework)"]
        direction TB
        EP["entrypoints<br/>cli (Typer) / api (FastAPI) / worker (Celery)"]
        AD["adapters<br/>providers/spotify<br/>advisors, profilers, enrichers / openrouter<br/>database (models + repositories)<br/>queue, storage, email, …"]
    end
    subgraph APP["application (orchestration)"]
        direction TB
        UC["use_cases"]
        ASVC["services: DiscoveryService,<br/>LLMUsageService, LLMBudgetService"]
        PORTS["ports (ABCs)<br/>repositories, providers,<br/>advisors, profilers, enrichers,<br/>security, queue, storage, email, …"]
        INP["inputs (command schemas)"]
        OUT["outputs (stats, LLM usage, progress events)"]
    end
    subgraph DOM["domain (pure Python)"]
        direction TB
        ENT["entities, value_objects"]
        UTL["utils, enums, const, exceptions"]
    end
    EP --> UC
    UC --> PORTS
    UC --> ASVC
    ASVC --> PORTS
    UC --> ENT
    AD -.implements.-> PORTS
    AD --> ENT
    PORTS --> ENT
```

The product depends on three things that change and fail independently: a streaming provider (Spotify today), an
LLM (any model behind the OpenRouter gateway), and a database. Each sits behind a port, so the use cases and the
matching logic are tested without any of them, and a vendor is swapped by adding an adapter.

| Layer | Path | May import | Contains |
|---|---|---|---|
| Domain | `museflow/domain/` | the standard library and a pure helper (`unidecode`) | Frozen-dataclass entities, value objects, pure helpers (text normalization, fingerprint), enums, constants, exceptions |
| Application | `museflow/application/` | domain only | Use cases, application services shared by the use cases, input schemas, outputs (what the use cases and ports hand to the entrypoints for display), port interfaces (`abc.ABC`) |
| Infrastructure | `museflow/infrastructure/` | everything | SQLAlchemy models and repositories, Spotify and OpenRouter adapters, settings, the Typer, FastAPI and Celery entrypoints |

The layering is enforced by import-linter: the contracts in `pyproject.toml` forbid an inner layer to import an outer one, the domain to import any framework, and the application one of the
infrastructure's ([#49](https://github.com/ychab/museflow/pull/49)). Three points are easy to miss:

- **The domain holds rules, not only data.** A `Track` computes its own fingerprint in `__post_init__`, from its title and artists normalized by `domain/utils`: that fingerprint is how a track is recognised across providers, imports and discovery runs. No I/O, deterministic, so it lives in the domain. A rule only one flow uses stays a pure helper next to its use case (`application/utils/`), with no class or injection around it.
- **Value objects are business values; outputs are not.** A value object is a word of the business language: a listening period, a discovery strategy, the blacklist of a user. The shapes the application only hands over for display (statistics, an LLM usage summary, progress events) carry no business rule, so they live in `application/outputs/`. The test is what a shape *is*, not which layer uses it today.
- **Ports are defined by the application, not by the infrastructure.** For example `AdvisorPort` ([`museflow/application/ports/advisor.py`](https://github.com/ychab/museflow/blob/main/museflow/application/ports/advisor.py)) exposes `get_discovery_artists(...)` in domain terms (`TasteProfile`, `Track`, `DiscoveryFocus`) and returns a `DiscoveryArtistStrategy`. Nothing in it mentions HTTP or JSON.

### The ports and their adapters

| Port (application) | Adapter (infrastructure) |
|---|---|
| `ProviderLibraryPort` (search, create / delete playlist, play) | `SpotifyLibraryAdapter`, built by `SpotifyLibraryFactory` |
| `ProviderOAuthPort` | `SpotifyOAuthAdapter` |
| `IdentityProviderPort` (log in with an account held elsewhere) | `GoogleIdentityProvider` |
| `ProviderStreamingHistoryPort` (parse an export file) | `SpotifyStreamingHistoryAdapter` |
| `ProviderCatalogPort` (album covers and a track's duration, read with the application's own credentials) | `SpotifyCatalogAdapter` |
| `AlbumCoverCachePort` (the covers, kept for a while) | `RedisAlbumCoverCache` |
| `JobProgressCachePort` (the current step of a running job) | `RedisJobProgressCache` |
| `FileStoragePort` (a user's files between their upload and their processing, keyed per user) | `LocalFileStorage`, a directory per user on a disk or a shared volume; `S3FileStorage`, the same keys in a bucket, at any service speaking the S3 API |
| `ArchivePort` (check, then extract, an archive a user gives) | `ZipArchiveAdapter` |
| `JobPublisherPort` (send a job to its task queue) | `CeleryJobPublisher` |
| `ProgressPort` (report the steps of a long flow) | `RichProgressAdapter` (CLI), `LogProgressAdapter` (worker); for a job, `CompositeProgressAdapter` hands each event to it and to `JobProgressAdapter`, which keeps the step for the client |
| `RateLimiterPort` | `RedisRateLimiter` |
| `UserNotifierPort` (the message: a link, a notice), `EmailSenderPort` (its sending) | `EmailUserNotifier`, `SmtpEmailSender` |
| `PushNotificationSenderPort` | `WebPushNotificationSender` |
| `AdvisorPort` | `OpenRouterAdvisorAdapter` |
| `TasteProfilerPort` | `OpenRouterTasteProfileAdapter` |
| `TrackEnricherPort` | `OpenRouterTrackEnricherAdapter` |
| `UnitOfWorkPort` (one short transaction per `async with` block, gives access to the repositories) | `SQLUnitOfWork`, a new session per block |
| One repository per aggregate ([`ports/repositories/`](https://github.com/ychab/museflow/tree/main/museflow/application/ports/repositories)) | `*SQLRepository` classes over the block's `AsyncSession`; they never commit, the unit of work does |
| `PasswordHasherPort`, `StateTokenGeneratorPort`, `AccessTokenManagerPort`, `RefreshTokenManagerPort`, `EmailTokenManagerPort`, `TokenCipherPort` | Argon2, a `random.SystemRandom` state-token generator, PyJWT, `secrets` and SHA-256, AES-SIV |

Where the vendor is an enum (`MusicProvider`), the entrypoints pick the adapter with a `match` in [`wiring.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/entrypoints/wiring.py), which builds the adapters for all of them. Adding a provider means one new `case` plus the adapter package. The LLM side needs no such switch: OpenRouter is the single adapter, and the vendor choice became a model setting per step ([LLM pipeline](../technical/llm-pipeline.md#model-choice-per-step)). The move from direct Gemini calls to the gateway replaced the adapters and the settings; the ports and the use cases did not change, apart from dropping the vendor enums.

### Three entrypoints, one application

The CLI (Typer), the API (FastAPI) and the worker (Celery, built by epic #271) do the same three things: parse their input (arguments, a request, a task message), build the adapters from the shared `Wiring` ([`wiring.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/entrypoints/wiring.py)), opened once per process, and call a use case. None of them holds business logic, so a flow runs the same from a terminal or as a background job queued by the API. The worker, the broker and the jobs table: [API and workers](../technical/api-and-workers.md).

## At a larger scale

- **Services along the ports.** A port is where an application splits when a part needs its own team, its own
  release or its own scale: the interface becomes a network contract (HTTP, gRPC, events), and the adapter a client
  of the new service. MuseFlow would split along its ports (import, profiling, recommendations and playlists,
  enrichment); the trade-off: [lessons learned](../product/lessons-learned.md#if-it-grew-services-not-one-app).
- **An anti-corruption layer** translates a vendor's model, or a legacy system's, into the application's at the
  border, so that its words never leak inward: the adapters and their mappers already do it on a small scale.
- **Contract tests** check that a fake behind a port behaves as the real adapter, and that a service still honours
  the contract its consumers rely on, once the port crosses a network.

MuseFlow needs none of them yet: it is one application, deployed as one, by one developer, and its ports already
mark where it would split.
