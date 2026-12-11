# Getting started

This page walks through the path from an empty install to a first playlist. Every step is a single
`museflow` command, run by the operator on the server; the full option reference lives in the
[command pages](commands/users.md). A user goes the same way through [the API](../api.md).

## Prerequisites

- MuseFlow installed and configured as described in the
  [README installation section](https://github.com/ychab/museflow#installation) (database, Spotify
  application credentials, settings).
- The CLI's redirect URI registered in the Spotify application, when connecting a Spotify account: see
  [`provider connect`](commands/provider.md#provider-connect).
- An OpenRouter API key configured, for the steps that call an LLM (`enrich tracks`, `taste build`,
  `playlist discover`, `playlist explore`).
- Your Spotify **Extended streaming history**, see [Spotify data export](../spotify-data-export.md).

The CLI is available as `museflow` when installed in the environment, or as `uv run museflow` from the
repository. Run `museflow --help` or `museflow <group> <command> --help` at any time.

Commands act on the user set by `MUSEFLOW_CLI_DEFAULT_EMAIL`, in the environment or in `.env`; the examples below
assume it is set. `--email` overrides it, and a command fails if neither is given. Some never use
the setting: the `users` commands, the `enrich` ones, which work on the catalog all the users share, the `llm` ones
given `--service`, and `llm usage`, which sums all the users and the service without `--email`.

## The flow

```mermaid
flowchart TD
    A["users create"] --> B["provider connect"]
    B --> C["tracks history<br/>(import the Spotify export)"]
    C --> D["rate history<br/>(optional)"]
    C --> E["enrich tracks<br/>(optional, LLM)"]
    D --> F["taste build<br/>(LLM, most expensive)"]
    E --> F
    C --> F
    F --> G["playlist discover<br/>(LLM, cheap)"]
    D --> X["playlist explore<br/>(LLM, cheap)"]
    C --> X
    C --> H["playlist history<br/>(local, no LLM)"]
    D --> H
    E --> H
```

### 1. Create a user

```bash
museflow users create --email user@example.com
```

The password is prompted for (hidden, with confirmation). See [`users`](commands/users.md).

### 2. Connect Spotify

```bash
museflow provider connect
```

A browser window opens on the Spotify consent page; once accepted, paste the URL the browser lands on (the page
does not load) into the terminal. See [`provider`](commands/provider.md).

### 3. Import the streaming history

Request the export first ([Spotify data export](../spotify-data-export.md)), then:

```bash
museflow tracks history --archive ~/Downloads/my_spotify_data.zip
```

A listen counts as a play from 90 seconds on, and each play is stored with its track, which keeps their count and
its first and last play. A shorter listen you ended with the next or previous button is kept as a skip: a track you
keep skipping and never played (not in your library) is left out of the discovery playlists. See [`tracks`](commands/tracks.md).

### 4. Rate tracks (optional)

```bash
museflow rate history --play
```

Scores from 0 to 10 are an explicit preference signal, on top of the play counts. They are used by
`taste build --rated-only`, by `playlist history --score-min`, and by the [`stats`](commands/stats.md)
commands. See [`rate`](commands/rate.md).

### 5. Enrich tracks (optional)

```bash
museflow enrich tracks
```

Adds genre, mood and language metadata to tracks with an LLM. Required for the `--genre`, `--mood` and
`--locale` filters of `playlist history`. See [`enrich`](commands/enrich.md).

### 6. Build a taste profile

```bash
museflow taste build --title "My profile"
```

Analyses the library with an LLM and stores a master taste profile (eras, personality archetype, life-phase
insights). Add `--rated-only` when enough tracks have been rated. See [`taste`](commands/taste.md).

### 7. Discover a playlist

```bash
museflow playlist discover
```

Asks the advisor for new tracks guided by the profile, matches them on Spotify, and creates a playlist.
Add `--dry-run` to preview the result without creating anything. See [`playlist`](commands/playlist.md).

## Your artists' tracks you missed

Once tracks are rated or the history is imported, `explore` plays the tracks you don't know from your favourite
artists, with no taste profile needed:

```bash
museflow playlist explore
```

See [`playlist explore`](commands/playlist.md#playlist-explore).

## The rediscovery path (no LLM call)

A playlist can also be built from the library itself, filtered and ordered by play count or score:

```bash
museflow playlist history --played-last-max 2023-12-31 --limit 30
```

This needs only steps 1 to 3 (a connected Spotify account is required to create the playlist). See the
[recipes](recipes.md) for more.

## What costs money

| Command | Calls an LLM | Notes |
| --- | --- | --- |
| `enrich tracks` | Yes | One request per batch of tracks (`--batch-size`). Use `--limit` to cap it. |
| `taste build` | Yes | The most expensive step: one request per listening period, 20 at most, over the whole history. Use `--resume` after an interruption. |
| `playlist discover` | Yes | A few small advisor calls (`DISCOVERY_MAX_ATTEMPTS`, 3 by default). Use `--dry-run` to avoid creating a playlist. |
| `playlist explore` | Yes | One advisor call per round, usually one round. Use `--dry-run` to avoid creating a playlist. |
| everything else | No | `playlist history`, `rate`, `stats`, `blacklist`, `llm usage`, exports and imports run locally. |

Each of them prints what it spent at the end; [`llm usage`](commands/llm.md) sums it over time.

!!! tip
    The `export` commands save LLM results, ratings, the blacklist and the playlists to YAML, so a database reset does
    not mean paying again. See [Back up and restore](recipes.md#back-up-and-restore-your-data).

## Imported files

An imported YAML file is read whole before anything is written, and refused whole: over 50 MB, holding YAML aliases
(`&` and `*`, which a file of ours never writes), or a value over its bound. A name takes 512 characters, a track
20 artists and 100 provider links: [Bounds](../../technical/data-model.md#bounds-one-per-word-of-the-domain).
