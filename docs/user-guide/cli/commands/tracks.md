# `tracks` commands

Import the streaming history, list the tracks you probably dislike, and delete tracks from the library.

## `tracks history`

Imports the extended streaming history: the zip archive Spotify delivers, or the directory it unzips to (see
[Spotify data export](../../spotify-data-export.md)).

```bash
museflow tracks history [--email <email>] (--archive <file> | --directory <path>) [OPTIONS]
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--archive` | | Zip archive of the export, as delivered. |
| `--directory` | | Directory containing streaming history JSON files. |
| `--provider` | `spotify` | Music provider to import streaming history from. |
| `--min-duration-played` | `90` | Minimum duration of a play, in seconds: for a test, as the API always takes 90. |
| `--batch-size` | `200` | Number of tracks to upsert per batch (1 to 500). |
| `--purge` / `--no-purge` | `--no-purge` | Purge existing tracks before import. |

**Prerequisites**

- The user exists.
- Either `--archive` or `--directory`, not both: the zip archive of the export, or a directory containing its
  `Streaming_History_Audio_*.json` files, wherever they sit in it. Other files of the export (video history,
  `Userdata.json`, ...) are ignored.

The history files are extracted from the archive, or copied from the directory, into a temporary directory for the time
of the import, deleted also when the import fails. Your export is left as it is. The archive is extracted within the
caps of an upload (`MUSEFLOW_HISTORY_EXTRACTED_*`, `MUSEFLOW_HISTORY_UPLOAD_ARCHIVE_MAX_ENTRIES`): an export of a decade
weighs about 12 MB, far below them. From either source, an import takes at most 500,000 plays and skips
(`MUSEFLOW_HISTORY_IMPORT_MAX_ENTRIES`): beyond, it fails before saving or purging anything.

**Example**

```bash
museflow tracks history --archive ~/Downloads/my_spotify_data.zip --min-duration-played 30
```

**Output.** While it runs, a progress bar on stderr counts the files read, then the tracks saved. Then a green
`Import successful in <duration>!` line and an _Import Streaming History Results_ table with
these rows: items read; items skipped (no timestamp, short play not ended by the user, no track ID); unique track
IDs; tracks already known; total play events; play events created (each play is saved once); total skip events; skip
events created; tracks created.

The import can be re-run with newer exports: only the plays and skips not saved yet are added, so the counts stay
exact. Use `--purge` to start from a clean library instead (this removes existing tracks of the provider and all your
skips first).

## `tracks rejected`

Lists the tracks you probably dislike: not in your library (never played), and skipped at least 3 times over at
least 2 days (see [Data model](../../../technical/data-model.md#track-and-its-plays)). Discovery never offers them,
and the advisor steers away from them. A listen of 90 seconds or more, once imported, takes a track off the list.

```bash
museflow tracks rejected [--email <email>] [--limit <n>]
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--limit` | all | Max rows in the table. |

**Output.** A _Rejected Tracks_ table, the most skipped first: artists, track, skips, distinct days.

## `tracks delete`

Deletes one track by its ID, or the tracks matching filters.

```bash
museflow tracks delete [--email <email>] (--id <uuid> | --artist <name> | --name <name> | --purge) [OPTIONS]
```

| Option | Default | Description |
| --- | --- | --- |
| `--email` | `MUSEFLOW_CLI_DEFAULT_EMAIL` | User email address. |
| `--id` | none | The ID of the one track to delete, as the API gives it. Can't be combined with `--artist`, `--name`, `--source` or `--purge`. |
| `--artist` | none | Filter by a part of the primary artist name (case-insensitive). |
| `--name` | none | Filter by a part of the track name (case-insensitive). |
| `--source` | `all` | Filter by track source: `all`, `history` or `discovery`. |
| `--provider` | none | Filter by music provider (`spotify`). |
| `--purge` | off | Delete all tracks, or only those matching `--source` and `--provider`. Can't be combined with `--artist` or `--name`. |
| `--yes`, `-y` | off | Skip confirmation prompt. |

Give `--id`, or `--artist` and/or `--name`, or `--purge`.

**Example**

```bash
museflow tracks delete --artist "Some Artist" --source history
```

**Output.** The matching tracks are listed, as `artists - name`, sorted by name (not with `--purge`). Unless `--yes` is given, a
prompt `About to delete N track(s) of <email>. Continue?` must be confirmed. Then `Deleted N track(s) of <email>.`, or
`No tracks found matching the filters.`.

!!! warning
    Deleting a track also deletes its rating, its plays and its place in the playlists. Use
    [`rate export`](rate.md#rate-export) first if the ratings should be kept. The tags stay, in the catalog the users
    share: they are back if the track is imported again.
