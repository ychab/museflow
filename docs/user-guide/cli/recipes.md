# Recipes

Task-oriented examples. They assume the [getting started](index.md) steps are done (user created, Spotify
connected, history imported) and use `user@example.com` as the account.

## Rediscover forgotten favourites

Tracks that were loved but have not been played for a long time. Rate some of the history first (see the next
recipe), then filter on score and on the last play date.

```bash
museflow playlist history \
  --score-min 7 \
  --played-last-max 2023-12-31 \
  --limit 30
```

By default, tracks already used in a previous history playlist are excluded, so running the command again
gives a fresh selection. Add `--sort score` to order by rating instead of play count, or `--group-by-artists`
to keep an artist's tracks together. Without any rating, drop `--score-min` and rely on the play count alone.

## Rate your history while listening

```bash
museflow rate history --play --limit 20
```

Each track plays on the active Spotify device and a score between 0 and 10 is asked for. Enter `s` to skip a
track for now, `u` to never be asked about it again. Tracks are proposed from the most played, and a low score
offers to blacklist the track or the artist. Restrict the session to one artist with `--artist`. See
[`rate`](commands/rate.md).

## A playlist for a mood or a language

From the library, with enriched tracks ([`enrich tracks`](commands/enrich.md#enrich-tracks) first):

```bash
museflow playlist history --mood chill --genre jazz --locale en --dry-run
```

`--genre`, `--mood` and `--locale` can be repeated and match any of the given values (OR logic) within the
same filter, while different filters are combined (AND). Remove `--dry-run` once the preview looks right.

For new music instead, tell the advisor what you want in your own words:

```bash
museflow playlist discover "energetic electronic, house and techno"
```

## Preview before creating

Both playlist commands accept `--dry-run`: the tracks are listed in a table and nothing is saved or created on
Spotify.

```bash
museflow playlist history --score-min 8 --dry-run
museflow playlist discover --focus roots_revival --dry-run
```

`discover --dry-run` still calls the LLM; `history --dry-run` does not.

## Keep an artist out of your playlists

```bash
museflow blacklist add-artist "Some Artist"
museflow blacklist list
```

Blacklisted artists and tracks are excluded from discovery. To undo, pass the ID shown by `blacklist list`:

```bash
museflow blacklist remove 3f2b8c1e-0000-4000-8000-000000000000
```

See [`blacklist`](commands/blacklist.md).

## Back up and restore your data

Ratings, the blacklist, playlists, LLM results and their cost history cannot be recomputed from the Spotify export for free.
Ratings and the blacklist are your own work, and the taste profile is the most expensive export: recreating it means a
full paid build. Export them to YAML:

```bash
museflow rate export      --output backup/ratings.yaml
museflow blacklist export --output backup/blacklist.yaml
museflow taste export     --output backup/taste.yaml
museflow playlist export  --output backup/playlists.yaml
museflow enrich export    --output backup/enrichment.yaml
museflow llm export       --output backup/llm-usage.yaml
museflow llm export       --service --output backup/llm-usage-service.yaml
```

After a database reset, re-import the history first, then restore in this order (no LLM call, no cost):

```bash
museflow tracks history   --archive ~/Downloads/my_spotify_data.zip
museflow rate import      --input backup/ratings.yaml
museflow blacklist import --input backup/blacklist.yaml
museflow taste import     --input backup/taste.yaml
museflow playlist import  --input backup/playlists.yaml
museflow enrich import    --input backup/enrichment.yaml
museflow llm import       --input backup/llm-usage.yaml
museflow llm import       --service --input backup/llm-usage-service.yaml
```

The enrichment and the usage of the service are those of the whole instance, the rest is one user's.

Tracks are matched by fingerprint. Ratings and playlists recreate the ones missing from the library; the enrichment
reports those missing from the catalog as "not found" and skips them, so it comes after. The profiles come before the playlists, and both before
the LLM usage, which links to them. The blacklist needs no track in the library: it is stored by name.

!!! warning "Export before upgrading"
    A new MuseFlow version may require a database reset. Run the exports with the version you have installed,
    *before* upgrading, then import them with the new one. As a safety net, `make db-dump` also writes a full SQL
    dump and prints its path.

From a clone of the repository, the Make targets chain this:

1. `make backup-export`, with the code you have installed: a full SQL dump (`db.sql`) and the seven exports above,
   in a new dated directory under `external_data/backups/` (or `BACKUP_DIR=path`).
2. Switch to the new code, then `make reset` and `make up`, which recreate an empty database and start the API.
3. `museflow users create --email <email>`.
4. `make backup-import`: runs the migrations, re-imports the history from `external_data/spotify_history` (or
   `HISTORY_DIR=path`), then the latest backup directory (or `BACKUP_DIR=path`).
5. `museflow provider connect`, needed by `playlist discover` and `rate --play` only.

If an import fails, go back to the previous code and run `make db-restore`: it restores the latest `db.sql` (or
`FILE=path`), user and provider token included. A dump only fits the schema it was taken from, so it is the way
back, never the way forward.

Two things are not backed up: the LLM budgets, to set again with [`llm budget set`](commands/llm.md#llm-budget-set), and
a discovered track in no saved playlist and never rated, which a later discovery can suggest again.

### Upgrade PostgreSQL to a new major version

The image of a new major version refuses to start on the volume of the old one, which holds its data in
`/var/lib/postgresql/<old major>/docker`. Upgrading in place with `pg_upgrade` needs both versions in one container, so
a dump and a restore carry the data across instead:

1. `make db-dump`, before switching to the new code: the old image writes `db.sql` and prints its path. Check the file
   is not empty: it is about to be the only copy.
2. `make down`, then `docker volume rm museflow_db_data`.
3. Switch to the code with the new image, then `make db-restore`: it starts the new version on an empty volume and
   loads the latest dump (or `FILE=path`).
4. `make up`.

The way back is the same with the old image: an empty volume, then `make db-restore` of the same dump.

## Find artists worth exploring

```bash
museflow stats candidates --max-tracks 3 --min-avg 8
museflow stats artists --sort quality --limit 10
```

See [`stats`](commands/stats.md).

## Check the taste profile against the library

```bash
museflow stats tags --by genre --tier macro
museflow stats tags --by mood --sort quality
museflow taste view
```

The tags ranked from the tracks alone, next to what the LLM made of them. See [`stats`](commands/stats.md#stats-tags).

## Track what the LLM costs

```bash
museflow llm usage --email user@example.com --by month
museflow llm usage --email user@example.com --by step --since 2026-11-01
museflow llm usage --by model --by effort --operation enrich
museflow llm usage --by user
```

`--by step` shows which phase of a build is worth moving to a cheaper model, `--by model --by effort` compares the
settings tried, `--by run` lists the runs one by one.
Without `--email`, the command sums all the users and the service, which pays the enrichment; `--by user` shows who
spends what. See [`llm`](commands/llm.md).

## Clean up after experiments

```bash
museflow playlist delete --purge --type discovery --include-remote
museflow tracks delete --source discovery --purge
```

The first command removes discovery playlists locally and on Spotify; the second removes the discovery tracks
from the library. Both ask for confirmation unless `--yes` is given. See
[`playlist delete`](commands/playlist.md#playlist-delete) and [`tracks delete`](commands/tracks.md#tracks-delete).
