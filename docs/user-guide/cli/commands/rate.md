# `rate` commands

Give tracks a score from 0 to 10. Scores are an explicit preference signal: they feed `taste build --rated-only`,
the `--score-min` / `--score-max` / `--sort score` options of [`playlist history`](playlist.md#playlist-history),
the [`stats`](stats.md) commands, and the blacklist prompts.

Both interactive commands (`history` and `playlist`) behave the same way. For each track the prompt is:

```text
[3/10] Some Artist - Some Track [played: 42x]
  Rate (0-10, s=skip, u=permanently skip) [s]:
```

| Input | Effect |
| --- | --- |
| `0` to `10` | Saves the score. |
| `s` (default, or Enter) | Skips the track for now; it will be proposed again later. |
| `u` (`rate history` only) | Permanently skips the track: it will not be proposed again, until a `--reset`. |

When the score is at or below the blacklist threshold (setting `DISCOVERY_BLACKLIST_SCORE_THRESHOLD`, default
`3`), two follow-up questions offer to blacklist the track and its artist (see
[`blacklist`](blacklist.md)). Each answer is saved as soon as it is given: stopping the session (Ctrl+C) keeps
what was already rated.

## `rate history`

Interactively rates unrated history tracks, ordered by play count (most played first).

```bash
museflow rate history [--email <email>] [OPTIONS]
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--limit` | `10` | Maximum number of tracks to rate. |
| `--reset` | off | Clear all existing history track scores and rating skips before rating. |
| `--play` | off | Play each track before rating. |
| `--play-provider` | `spotify` | Provider to use for playback. Requires `--play` (an error otherwise). |
| `--artist` | none | Filter by primary artist (case-insensitive). |

**Prerequisites.** Imported history. For `--play`, a connected Spotify account and an **active Spotify device**
(a desktop, mobile or web player that plays, or did a short while ago: opening the app is not enough). When no
device is found, the command asks to start one, then retries; if the device is still unavailable it stops the session.
A track that can't be played (not linked to the provider, or Spotify fails) is rated all the same.
The playback is paused once the last track is rated.

**Example**

```bash
museflow rate history --play --limit 25
```

**Output.** The prompts above, then `Saved N rating(s). X track(s) and Y artist(s) blacklisted. Z track(s)
permanently skipped.`, or `No unrated history tracks.`. With `--reset`, a confirmation is asked first and the
number of tracks cleared is printed.

## `rate playlist`

Interactively rates the tracks of a discovery playlist, or, when no playlist is given, all the unrated discovery
tracks.

```bash
museflow rate playlist [playlist_id] [--email <email>] [OPTIONS]
```

| Argument / option | Default | Description |
| --- | --- | --- |
| `playlist_id` | none | Playlist UUID to rate. |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--reset` | off | Clear all existing discovery track scores and rating skips before rating. Without a playlist only (an error otherwise). |
| `--limit` | `20` | Max unrated tracks to show (queue mode only). |
| `--play` | off | Play each track before rating. |
| `--play-provider` | `spotify` | Provider to use for playback. Requires `--play` (an error otherwise). |

`--play` works as in [`rate history`](#rate-history).

**Examples**

```bash
museflow rate playlist --play
museflow rate playlist 3f2b8c1e-0000-4000-8000-000000000000
```

**Output.** Same prompts and summary as `rate history`, or `No unrated discovery tracks.`. With `--reset`, a
confirmation is asked first and the number of tracks cleared is printed.

## `rate export`

Exports ratings (and permanent skips) to a YAML file. Tracks are identified by fingerprint, so the file can be
restored after a database reset. Each entry also holds what recreates its track (name, artists, album, source,
provider links): a discovered track never played comes back on import, even though the streaming history lacks it.

```bash
museflow rate export [--email <email>] --output <path>
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--output` | required | Path to the output YAML file. |

**Output.** `Exported N rated track(s) and M permanently skipped track(s) to <path>`.

## `rate import`

Restores ratings from a YAML file produced by `rate export`.

```bash
museflow rate import [--email <email>] --input <path>
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--input` | required | Path to the input YAML file. |

A track missing from the library is recreated from its entry, so import the history first: a track it brings back
keeps its plays. A file holding a value over its bound is refused whole: [Imported files](../index.md#imported-files).

**Output.** `Imported N score(s) and M permanent skip(s), recreated C missing track(s).`.
