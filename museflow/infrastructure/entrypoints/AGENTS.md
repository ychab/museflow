# Entrypoint rules

Rules shared by the API, the CLI and the worker under `museflow/infrastructure/entrypoints/`, on top of the root
`AGENTS.md`. Each entrypoint adds its own: `api/AGENTS.md`, `cli/AGENTS.md`.

- **Wiring:** the `Wiring` class (`entrypoints/wiring.py`) builds each adapter from the settings and the resources of
  the process (the session factory), in one place for every entrypoint. It is the composition root of the process:
  it holds the process resources and builds the adapters (what other stacks call a DI container). Each entrypoint
  opens one per process with `Wiring.open()`, which creates those resources in the running event loop and closes them
  on exit, then reaches it
  through its own `get_wiring` (a FastAPI dependency, `cli/dependencies.py`). Its methods are `build_*`
  (`wiring.build_provider_library(...)`): a new instance the caller owns, an async context manager when the adapter
  holds a client, apart from a CRUD `create` and from the `get_*` that hand over what the entrypoint already holds.
  A resource of the process (a pool, a client) goes in `open()` and the constructor, never in a `build_*` signature;
  its factory lives in `infrastructure/resources/`, which imports no adapter nor entrypoint (import-linter): the
  adapters get the client, they never build it.
  The wiring imports no entrypoint nor framework (import-linter).
- **Entrypoint parameters** are declared with `Annotated`, never with a framework marker as their default: the type
  carries the `Query`, `Depends`, `typer.Option` or `typer.Argument`, the default stays a plain value
  (`limit: Annotated[int, Query(ge=1)] = 20`), and the function can be called without the framework. A dependency or
  an option several entrypoints take is an alias (`CurrentUserDep` in `api/dependencies.py`, `EmailOption` in
  `cli/options.py`). A parameter without a default after one with a default makes the parameters keyword-only (`*`)
  rather than reordering them; a mutable or computed default goes in `default_factory`. A guard that returns nothing
  (a rate limit) goes in the route decorator's `dependencies=[Depends(...)]`: a parameter would hold a `None` the route
  never reads.
