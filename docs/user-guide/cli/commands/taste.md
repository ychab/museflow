# `taste` commands

Build and manage master taste profiles: an LLM analysis of the library (musical eras, personality archetype,
life-phase insights) that guides [`playlist discover`](playlist.md#playlist-discover).

## `taste build`

Builds a master taste profile from the library.

```bash
museflow taste build [--email <email>] --title <title> [--name <name>] [OPTIONS]
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--title` | required | Profile title, as shown (`"Soirées d'hiver"`), 255 characters at most. |
| `--name` | the title as a slug (`soirees-d-hiver`) | Profile name keying it, unique per user: letters, digits, `-` and `_`, 64 at most, as it keys the profile in the API's URLs. |
| `--resume` / `--no-resume` | `--no-resume` | Resume from last checkpoint, on the periods its first try cut: what was imported, rated or deleted since is left for the next build. `--rated-only` must match the first try. A profile already finished is shown as it is, with nothing paid. |
| `--rated-only` / `--no-rated-only` | `--no-rated-only` | Restrict seed tracks to only those the user has explicitly rated (score 0-10): the periods are cut from their plays only. |
| `--segment-model` | `OPENROUTER_PROFILER_SEGMENT__MODEL` | OpenRouter model id for the per-batch segment step (e.g. `google/gemini-3.1-flash-lite`). |
| `--merge-model` | `OPENROUTER_PROFILER_MERGE__MODEL` | OpenRouter model id for the step merging each segment into the profile. |
| `--reflect-model` | `OPENROUTER_PROFILER_REFLECT__MODEL` | OpenRouter model id for the final reflection step. |
| `--verbose` | off | Show the LLM usage per step and model instead of a one-line total. |

**Prerequisites**

- Tracks imported with [`tracks history`](tracks.md#tracks-history).
- An OpenRouter API key (`OPENROUTER_API_KEY`). This command calls the LLM and is the most expensive step of the
  flow.

Each step's model must support structured outputs: the command checks the three models against the OpenRouter catalog
before any call, and stops with a suggestion on a typo.

The profile is built from the whole listening history, cut into listening periods (20 at most) of the same number of
plays, each seeded with the tracks played in it (its 2,000 most played at most): a library of about 10,000 tracks is
profiled in full for about $0.30. Without `--rated-only`, all tracks are candidates and rated ones are annotated with
their score. With it, only rated tracks seed the profile, which is useful once a significant part of the library has
been [rated](rate.md).

If a build is interrupted (rate limit, network), the command stops with `Build paused at batch X/Y` and exits
with an error. Run the same command again with `--resume` to continue from the checkpoint. This also applies if the final reflection step fails (reported as the last batch, e.g. `3/3`): only that step is repeated.

**Example**

```bash
museflow taste build --title "My profile"
museflow taste build --title test --reflect-model anthropic/claude-sonnet-4.5
```

**Output.** While it runs, a progress bar on stderr counts the listening periods, then a live line follows the
reflection; each ends with a `✓` line giving its duration and cost. With `--resume`, a `↻ Resumed at 2/4 period(s), from
the checkpoint` line says where the build picks up. Then a panel shows the profile: its name, the personality archetype,
the tracks, the share of the plays they cover, the eras and logic version, the eras with their start and end dates, and the
life-phase insights; a line below gives the model of each step (segment, merge, reflect). Last, one line gives the LLM
calls, their cost and the elapsed time; with `--verbose`, an `LLM usage` table details the calls, tokens, cost and time
per step and model. It is printed after a pause too, since those calls were paid.

**Interrupting it.** Ctrl+C stops the build with exit code 130: the periods done are saved, and `--resume` continues
after them.

**One build per profile.** While a build runs, another build of the same profile name stops at once with an error,
before any LLM call. A build killed without stopping cleanly (machine shut down, `kill -9`) holds the name until its
lease expires, 15 minutes after its last saved period (`TASTE_PROFILE_BUILD_LEASE_MINUTES`); `--resume` works again
then.

## `taste list`

Lists all taste profiles of a user.

```bash
museflow taste list [--email <email>]
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |

**Output.** A table with ID, name, title, a `✓` on the default profile, logic version, status, tracks and last update, or `No taste profiles found.`.
A profile whose build was paused shows an in-progress status and cannot be used for discovery until completed.

## `taste set-default`

Chooses the default profile: the one that guides [`playlist discover`](playlist.md#playlist-discover) without `--name`.

```bash
museflow taste set-default [--email <email>] --name <name>
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--name` | required | Profile name (unique per user). |

The first profile built is the default until another one is chosen or it is [deleted](#taste-delete): building or
rebuilding a profile never changes it.

A profile still building can be the default: `playlist discover` is refused until its build completes, unless `--name`
gives another one.

**Output.** `Taste profile '<name>' is now the default of <email>.`, or an error if no profile has that name.

## `taste view`

Displays one profile in detail.

```bash
museflow taste view [--email <email>] --name <name> [--format json|python|html]
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--name` | required | Profile name (unique per user). |
| `--format` | `json` | Output format: `json`, `python`, or `html` (browser). |

**Example**

```bash
museflow taste view --name my-profile --format html
```

`html` writes a report to a file and opens it in the default browser.

## `taste delete`

Deletes one profile.

```bash
museflow taste delete [--email <email>] --name <name> [--yes]
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--name` | required | Profile name (unique per user). |
| `--yes`, `-y` | `false` | Skip the confirmation prompt. |

**Output.** `Taste profile '<name>' of <email> deleted.`, or an error if no profile has that name. Discovery playlists built from
the profile are kept; they only lose their link to it. A paused build is deleted with its checkpoint.
When the default profile is deleted, the most recently created one left becomes the default.

!!! warning
    Recreating a deleted profile takes a full LLM build.
