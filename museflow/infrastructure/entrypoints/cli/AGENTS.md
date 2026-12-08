# CLI rules

Rules for the Typer entrypoint under `museflow/infrastructure/entrypoints/cli/`, on top of the root `AGENTS.md` and
`entrypoints/AGENTS.md`. Its tests follow the CLI section of `tests/AGENTS.md`.

- **CLI:**
  - Each Typer command is a thin sync wrapper calling `run_logic()` (`cli/dependencies.py`) on a co-located
    `<command>_logic` function (never a `_`-prefixed name): it runs the logic like `asyncio.run()`, with the wiring
    opened for the run and closed at the end. A command that must print between two steps runs them in one
    `init_logic_runner()` (`provider/connect.py`): the pooled connections are bound to its event loop. The logic
    builds what it needs from `get_wiring()`, held in a local `wiring` when it builds several things.
  - The callback is `<group>_<command>_command`, its logic `<group>_<command>_logic`, one
    `<group>_<command>_<step>_logic` per step when the command runs several (`provider_connect_start_logic`), with the
    CLI names (dashes become underscores). The group looks redundant inside its module, but a reader skimming a test
    or a search result sees which command it is (`playlist_history_logic`, not `history_logic`), and every name stays
    unique. The decorator always names the command (`@app.command("history")`): without it, Typer would derive
    `playlist-history-command` from the function name.
  - `*_logic` returns data or raises; it never prints. All output (messages, Rich tables) belongs in the
    `@app.command` callback. Exception: an interactive prompt that drives the logic mid-loop, with what it shows the
    user to answer (the track before its rating, the tracks listed before a delete confirmation).
  - Option order: filters (`--force`, `--provider`), then processing config (`--batch-size`), then the cap (`--limit`).
  - Output reads in blocks: a step with its details, a panel, a table, the cost line. One blank line sets a block
    apart from the next, never inside one, never two in a row.
  - `--verbose` shows the user the details of a run, rendered from the progress events and the results; DEBUG logs
    are the developer's diagnostics, set by the environment. Never a DEBUG line to tell the user something, nor a
    `--verbose` detail that only repeats a log.
