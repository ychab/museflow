# Architecture

MuseFlow follows Clean / Hexagonal Architecture: its layers, its ports and their adapters, and why, are taught in
[Ports and adapters](../system-design/ports-and-adapters.md). This page follows one flow through them, then lists the
conventions that shape the code.

## One flow end to end: `playlist discover`

The most connected command. It touches every port.

```mermaid
sequenceDiagram
    autonumber
    participant CLI as CLI playlist_discover_logic
    participant DI as entrypoints/wiring.py
    participant UC as CreateDiscoveryPlaylistUseCase
    participant UoW as Unit of work (short SQL blocks)
    participant Adv as AdvisorPort (OpenRouter adapter)
    participant Lib as ProviderLibraryPort (Spotify adapter)

    CLI->>DI: provider library (Spotify OAuth client inside), advisor
    CLI->>UoW: block: user by email, auth token
    CLI->>UC: create_playlist(user, config)
    UC->>UoW: block: taste profile (named or latest), blacklist, liked and disliked tracks
    loop up to max_attempts, stop once playlist_limit reached
        UC->>Adv: get_discovery_artists(profile, prompt, focus, artists already asked, liked and disliked tracks)
        Adv-->>UC: DiscoveryArtistStrategy (artists, each with the sound wanted and a score)
        UC->>Lib: search_artist_tracks per artist
        UC->>UC: filter_by_artist: keep the tracks crediting that exact artist
        UC->>UoW: block: drop tracks the user already knows (by fingerprint)
        UC->>Adv: pick_discovery_tracks(strategy, unknown tracks per artist)
        Adv-->>UC: picked tracks with a fit score
    end
    UC->>UC: sort by fit score, cap per credited artist, trim
    UC->>Lib: create_playlist
    UC->>UoW: one block: upsert tracks as DISCOVERY source, save playlist and its tracks
    UC-->>CLI: CreateDiscoveryPlaylistResult
    CLI->>CLI: render panel and tables
```

What the diagram encodes, with the reasoning behind each step:

1. **Composition happens in the entrypoint.** `discover_logic` gets a unit of work and opens each adapter inside an `AsyncExitStack`, so every HTTP client is closed even on failure, then hands finished objects to the use case. The use case never instantiates a repository or a client.
2. **The advisor names artists, the catalogue gives the tracks.** An LLM knows niche artists far better than their discographies: asked for titles, it invented some and repeated the genre's canon the user already knew. So it names artists, each with the sound wanted from them; the provider returns their real tracks; the known and blacklisted ones are dropped locally; and a second call picks among what is left, by short ids, so no title can be invented. The why, with the numbers: [Discovery: from titles to artists](../product/discovery-by-artists.md).
3. **One round usually fills the playlist.** When it does not, the use case runs another, up to `DISCOVERY_MAX_ATTEMPTS`, excluding the artists already asked, and stops early when the advisor has no artist left to suggest. Each round is reported (`artists / unknown tracks / picked`) so the user can see where candidates were lost. Every database access is a short `async with uow:` block, closed before the next advisor or catalogue call: a block opens a session from the pool and closes it on exit, so no connection sits *idle in transaction* while the model thinks, which can take minutes. `enrich tracks`, `taste build` and the interactive `rate` commands follow the same rule. Why this design, and what came before it: [Short transactions and the unit of work](../system-design/unit-of-work.md).
4. **"Known" is decided by fingerprint**, not by provider id, so a re-release or a different catalogue entry of a track the user already played is still excluded (see [Data model](data-model.md)).
5. **The cap counts every credited artist.** Tracks are sorted by the advisor's fit score, then capped per artist (`DISCOVERY_MAX_TRACKS_PER_ARTIST`), a featured appearance included: the artists of one scene feature on each other's tracks, and a cap on the primary artist alone let one of them fill the playlist. An artist whose own tracks the prompt asks for is not capped.
6. **Side effects come last, remote first.** The remote playlist is created first; only then are the discovery tracks upserted (so they are excluded from future sessions) and the local playlist row saved. A provider failure therefore leaves nothing behind locally. The tracks upsert and the playlist save then run in one block of the unit of work: a database failure keeps neither. Elsewhere, flows open one block per step, so paid LLM batches and checkpoints are kept when a later step fails. See [Known gaps](privacy-and-data.md#known-gaps).

## Conventions and why they exist

The rules are written down in [`AGENTS.md`](https://github.com/ychab/museflow/blob/main/AGENTS.md) (the contract loaded into every AI session, see [AI-assisted development](ai-assisted-development.md)). The ones that shape the code most:

| Convention | Reason |
|---|---|
| Entities are `@dataclass(frozen=True, kw_only=True)`; validation only in `__post_init__`; computed permanent fields (the track fingerprint) set there with `object.__setattr__` | Immutability removes a class of aliasing bugs; no framework means domain tests need no fixtures; business invariants (a track has a name, an artist and a provider link) fail at construction |
| No database limits in the domain (no `varchar(255)` checks) | A storage concern must not leak into business rules |
| Ports are ABCs that accept input schemas and return entities | Use cases stay framework-free and are tested with `AsyncMock` instead of fakes |
| SQLAlchemy models are `MappedAsDataclass` with symmetric `from_entity` / `to_entity` | One place maps each direction, repositories never build models field by field. Every model implements `to_entity`; `from_entity` exists on the two models whose repositories write whole entities (`Track`, `Playlist`), although the contract asks for both everywhere |
| Use cases are plain async functions; a class only when injected state is needed (for example `CreateDiscoveryPlaylistUseCase`) | Function by default, class when the constructor genuinely carries dependencies |
| Parameters grouped by role: inputs, then the unit of work, then other ports; DI parameters contiguous | Callers use keywords, so order is documentation; a consistent order makes a signature scannable |
| CLI commands are thin sync wrappers around a `run_logic()` of a `<command>_logic` coroutine; the logic returns data and never prints | Output stays in the callback, so logic is unit-testable without capturing stdout, and the same logic can be reused |
| `HttpClientMixin` first, port second in the base class list (`class OpenRouterAdvisorAdapter(OpenRouterAdapterMixin, AdvisorPort)`) | The mixin supplies concrete methods (`close`, the async context manager) that the port declares abstract. With the port first, Python's MRO would find the abstract version first and the class could not be instantiated. |
| Repeated closures are centralised as decorators (`@self_heal`, tenacity's `@retry`) or shared by composition (`OpenRouterClient`) | Three LLM adapters share the same failure handling; copy-paste would drift |

!!! note "What is enforced by tooling"
    Most of the rules above are enforced by review (human and agent), not by tooling. Three exceptions: the layering itself is enforced by import-linter (which layer may import what, and no framework in the domain), the ban on `assert` in production code by Ruff (rule `S101`, ignored under `tests/`), and full type annotation by mypy in strict mode (see [Quality & testing](quality.md)).
