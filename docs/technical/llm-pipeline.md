# LLM pipeline

Three components use a language model, and each sits behind a port so the use cases never see a vendor, a prompt or a JSON payload:

| Component | Port | Where | Job |
|---|---|---|---|
| Profiler | `TasteProfilerPort` | `adapters/profilers/openrouter/` | Condense a listening history into a structured taste profile |
| Advisor | `AdvisorPort` | `adapters/advisors/openrouter/` | Pick artists for the user, then tracks among their catalogue the user does not know, guided by the profile |
| Enricher | `TrackEnricherPort` | `adapters/enrichers/openrouter/` | Tag tracks with genres, moods and language |

A design stance runs through all of them: **the model proposes, deterministic code disposes.** Output is constrained by a JSON response schema, validated by Pydantic, restricted to closed vocabularies, chosen among the real catalogue, and filtered against what the user already knows or has blacklisted. The model never writes to the database or to the provider directly.

## Gateway: OpenRouter

Every LLM call goes through [OpenRouter](https://openrouter.ai), an OpenAI-compatible gateway in front of many model vendors. The three adapters share one `OpenRouterClient` ([`common/llm/client.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/common/llm/client.py)), built by composition, which owns the HTTP envelope, the retries and the reply parsing. An adapter only holds its prompts, its response schema and the settings of its steps.

Each request carries:

- **A strict JSON schema** (`response_format: json_schema`, `strict: true`), built with `JsonSchemaProperty` ([`common/llm/json_schema.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/common/llm/json_schema.py)): `additionalProperties: false` on every object, every property required, optional values expressed as nullable types. Strict mode forbids free-form keys, so the profile's `{tag: weight}` maps travel as lists of `{key, value}` pairs, one list per vocabulary tier (`genre_macro`, `genre_meso`, `genre_micro`, `mood`); the reflect prompt embeds the profile in that same shape, so the model reads what it must write back.
- **Provider preferences**: `require_parameters: true`, so OpenRouter only routes to endpoints that support structured outputs and every tuning parameter the step sends; `zdr: true` (Zero Data Retention, `OPENROUTER_ZDR`, on by default) and `data_collection: deny`, see [Privacy and data](privacy-and-data.md).
- **Fallback models**, tried in order by OpenRouter when the main model fails. The model that actually answered is logged at DEBUG.

**Fail fast on a misconfigured model.** Before any paid call, each command checks its step models (and their fallbacks) against OpenRouter's public model catalog: an unknown id fails with a "Did you mean" suggestion, a model that lacks a parameter the step sends (structured outputs, reasoning, temperature, max tokens) fails with the missing list, and a model that does not accept the step's reasoning effort fails with the efforts it accepts (the catalog's `reasoning.supported_efforts`; a model listed without them is not checked). With ZDR on, it also reads the public list of Zero Data Retention endpoints (`GET /endpoints/zdr`): a model with no ZDR endpoint, or whose ZDR endpoints lack one of those parameters, fails before any paid call too. Without that check, OpenRouter only refuses it on the first completion, with a 404 "No endpoints found matching your data policy". The check remains a necessary condition: OpenRouter picks the endpoint at request time.

## Portable response schemas

Any step can run on any model, so a response schema must be accepted by every provider behind OpenRouter, not only by the default one. Provider rejections taught three rules, which `JsonSchemaProperty` enforces and a unit test (`test_schema_portability.py`) checks on every real schema:

- **An enum holds at most 100 values.** Gemini rejects a larger one with a bare `400 INVALID_ARGUMENT`. A larger vocabulary is split across fields, which is why genres travel as one field (or one weight list) per tier.
- **`anyOf` does not get around the limit:** Gemini adds up the values of every branch.
- **A nullable enum is `anyOf [enum, null]`.** The OpenAI shape, `type: ["string", "null"]` with an `enum`, is rejected by Anthropic.

The live suite (`tests/integration/live/openrouter`) sends the real schemas to a few model families before a release.

## Model choice per step

Each step has its own `LLMSettings` ([`museflow/infrastructure/settings/openrouter.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/settings/openrouter.py)): `MODEL`, `MAX_TOKENS`, `REASONING_EFFORT`, `TEMPERATURE` and `FALLBACK_MODELS`. `MODEL` and `REASONING_EFFORT` are required and have a default per step; the others are left to the provider. The effort is always sent because OpenRouter's reply does not say which effort a provider applied by default: an explicit one is the only way to know what a call ran at, and to record it. The defaults are each model's own default in OpenRouter's catalog (`reasoning.default_effort`), made explicit, except a low effort on the merge step. A model that does not reason cannot be used, since it rejects the `reasoning` parameter; `none` turns reasoning off on the models that accept it. Changing a step's model may require changing its effort too: not every model accepts every effort, and the check below says which. A field is overridden with a nested environment variable, and the step keeps its other defaults:

```bash
OPENROUTER_ENRICHER__MODEL=openai/gpt-5-nano
OPENROUTER_PROFILER_REFLECT__REASONING_EFFORT=high
OPENROUTER_ADVISOR__FALLBACK_MODELS=["anthropic/claude-sonnet-4.5"]
```

The CLI also overrides the model for one run: `enrich tracks --model`, `taste build --segment-model / --merge-model / --reflect-model`, `playlist discover --model`. Current defaults:

| Step | Setting | Default model | Volume | Why this tier |
|---|---|---|---|---|
| Profile segment | `PROFILER_SEGMENT` | `google/gemini-3.1-flash-lite` | One call per listening period: one per 200 played tracks, 20 at most | High volume, narrow task: classify the tracks of a period into tags and weights against a closed vocabulary. A small, cheap model is enough |
| Profile merge | `PROFILER_MERGE` | `google/gemini-3.5-flash` | One call per period after the first | Judges whether a segment continues the last era, and names an era when the timeline is full: a few eras in, two fields out, the code assembling the profile. A step up from the lite tier, with a low reasoning effort: on the same seeds it gave the same profile structure for 56% less than the default effort (#82) |
| Profile reflect | `PROFILER_REFLECT` | `google/gemini-3.1-pro-preview` | **One call per build** | The only step that writes narrative and judgement (archetype, life-phase insights, behavioural traits). Run once, so the most capable model is affordable |
| Advisor | `ADVISOR` | `anthropic/claude-sonnet-5.5` | Two calls per round (artists, then picks), one round per playlist in practice, `DISCOVERY_MAX_ATTEMPTS` at most (default 3) | Needs musical knowledge and instruction-following, called interactively. Chosen by ear over three Gemini models on real playlists (#163); about $0.06 a playlist since discovery picks artists first (#174). Gemini 3.5 Flash was no cheaper on that flow, as it reasons longer |
| Enricher | `ENRICHER` | `google/gemini-3.1-flash-lite` | One call per batch of 200 tracks | Pure classification into closed vocabularies, repeated over the whole library |

The principle is to spend model capability where one call has outsized influence on the result (the single reflection pass, the merge that every later step builds on) and use the cheapest tier where the work is high-volume and constrained. The defaults stay on Gemini, as before the gateway, but on 3.x models: the 2.5 Flash and Flash Lite models MuseFlow used have no Zero Data Retention endpoint, so ZDR routing refuses them. They were not benchmarked against other vendors, so treat the tiering as a reasoned default, not a measured optimum. Comparing models is now a `--model` flag away.

!!! note "Reasoning tokens count against `MAX_TOKENS`"
    On reasoning models, the hidden reasoning is billed and counted as output tokens. A low `MAX_TOKENS` can cut the JSON off (`finish_reason: length`), which fails the call as truncated, and the retry is paid again. Each step's default is a wide cap, about twice the longest output measured on that step (#263): it stops a runaway reply, nothing else. The enricher's output grows with its batch size: raise its cap with a larger `--batch-size`.

## Profiler: periods, merge, reflect

```mermaid
flowchart TD
    A["Seeds: every track played at least once"] --> B["Split the plays, oldest first, into periods of equal plays (one per 200 played tracks, 20 at most)"]
    B --> C["Seed each period with its tracks, the 2,000 most played at most"]
    C --> D{"Resume and checkpoint exists?"}
    D -- yes --> E["Load partial profile, skip finished periods"]
    D -- no --> F["Period 1"]
    E --> F
    F --> G["Segment: period to partial profile (lite model)"]
    G --> H{"First period?"}
    H -- yes --> I["Partial profile becomes the foundation"]
    H -- no --> J["Merge: the model decides the timeline (mid model), the code assembles the profile"]
    I --> K["Save checkpoint, status BUILDING"]
    J --> K
    K --> L{"More periods?"}
    L -- yes --> M["Optional throttle sleep"] --> G
    L -- no --> N["Reflect: add archetype and traits (pro model)"]
    N --> O["Sort timeline, upsert, status FINISHED, clear checkpoint"]
    G -. rate limit or invalid reply .-> P["Raise TasteProfileBuildPaused, run again with --resume"]
    J -. rate limit or invalid reply .-> P
    N -. rate limit or invalid reply .-> P
```

Source: [`taste_profile_build.py`](https://github.com/ychab/museflow/blob/main/museflow/application/use_cases/taste_profile_build.py) (orchestration) and [`profilers/openrouter/client.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/profilers/openrouter/client.py) (prompts).

Design decisions:

- **Map, then fold, then reflect.** A 10,000-track history does not fit comfortably in one prompt and a single huge prompt is fragile. Each period is summarised independently (segment), then folded into a running profile (merge). The final reflection sees only the profile, never raw tracks.
- **Listening periods, from every play** ([`TrackPlaySQLRepository.get_periods`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/database/repositories/track_play.py), #139). The plays, oldest first, are dealt into periods holding the same number of plays (SQL `ntile`), so a dense year gets more periods than a quiet one; each period is seeded with the tracks played *during* it, most played first, and the prompt gives each track its plays in the period. The code, not the model, dates the era, with the period's own dates. A track replayed years later seeds each period it was played in, and a track never played (a discovery not listened to) seeds none. Before, seeds were the most played tracks overall, dated by their last play only: on the author's library, 7 of 14 eras fell in the last 10 months; with periods, 20 periods of about 5,900 plays span 2017 to 2026, built from 10,160 seed slots over 4,071 distinct tracks.
- **The model judges, the code merges** ([`domain/utils/taste.py`](https://github.com/ychab/museflow/blob/main/museflow/domain/utils/taste.py)). The merge prompt carries only the last era and the segment's era, and the model answers one question: does the segment continue that era, more than 80% similar (most of its moods among the era's, its fingerprint close)? If so, the code extends the era's end date and keeps its label (a label broadened at each merge would absorb every later segment); otherwise it appends the segment's era. The model alone sways from one extreme to the other with the wording, on the author's library of 20 periods (#489). Asked to refuse when in doubt and when the era's label no longer fits, it absorbed 4 segments out of 19, leaving 15 eras of near-identical moods and the two oldest force-merged. On similarity alone, it absorbed 17, leaving 3 eras, the first spanning 7 years. Neither the fingerprint nor the moods, 12 values of a closed vocabulary, tell apart neighbouring periods of a steady listener. So the code bounds the decision: an era spanning 3 periods absorbs no more, without asking the model, which keeps a grain of time whatever the model judges (7 eras at least for 20 periods); only the forced merge of the two oldest eras spans more. On the same library, it gave 7 eras of 3 periods, the model absorbing each time the cap allowed it, for about $0.25 a build. The reflection, which returns the whole profile, keeps the code's timeline: the model fills only the fields of its reflection. Past 15 eras, the code merges the two oldest (spanning dates, averaged fingerprint, moods of both), under a label the model names when the timeline is full. An era label names the music, never dates or the processing ("batch"), since the code keeps the dates in `started_on` and `ended_on`, and a merge would make those of a label stale. `core_identity` is an average weighted by plays (a period of 5,000 plays merged into a profile of 15,000 weighs a quarter), so it is the mean over the listening whatever the period size, and `current_vibe` is replaced wholesale: arithmetic the model used to do while rewriting the whole profile at every merge, which made the merge most of a build's cost. The two fields encode a product opinion: long-term identity is the whole library, current mood is the latest segment. A fixed 0.3 weight per segment, as before, kept in fact only the last few periods, more or fewer of them with their size. Every weight is rounded to 3 decimals and those that round to 0 are dropped, so later prompts do not carry noise.
- **The whole history, under two bounds** (#487). A profile seeds every track played, as a partial one has no use of its own: a cap of 3,000 seed slots saw 1,792 of the 10,145 tracks of the author's library, 68% of the plays. What stays bounded is the work, not the history ([`domain/const.py`](https://github.com/ychab/museflow/blob/main/museflow/domain/const.py)):
    - **the number of periods**, one per 200 played tracks and 20 at most, bounds the cost: each period is a segment and a merge. Each period then holds about one era of the 15-era timeline: on a library of about 10,000 tracks, 50 periods meant many forced merges of the oldest eras, which squeezed 2017 to 2024 into a single era, while 20 spread the timeline over the whole history. More periods to seed a larger library would make the cost grow with it: rejected.
    - **the tracks of a period**, 2,000 at most, bound a segment prompt: about 14 tokens a track over a fixed part of about 4,600 (instructions, vocabulary, response schema), so about 33,000 tokens at the bound, counted locally from the built prompts against the tokens billed for a real build. The author's fullest period held 1,809 tracks; at 1,000, 2,300 tracks would have been left out.

    Below the bounds, every track played in a period seeds it: the author's 10,145 tracks fill 24,206 slots in 20 periods, for about $0.30, the merges and the reflection costing more than the segments. Above them, each period keeps its most played tracks and leaves out those played once or twice in it, which carry the least signal. The share of the plays the seeds cover is logged and kept in `profiler_metadata.seeds`, with the number of periods; `tracks_count` counts each track once, wherever it was replayed.
- **No short trailing period.** Periods hold the same number of plays by construction, so none is a handful of tracks that would replace the current vibe and add an era of its own (#136).
- **User ratings are part of the signal.** Each track line carries its plays in the period and, if rated, the score. The prompt tells the model to treat high scores as confirmed anchors and minimum scores as anti-preferences.
- **Checkpoint and pause.** A checkpoint after every period, and a pause on a rate limit or an unusable reply, the reflection included: [Checkpoints](../system-design/checkpoints.md#the-taste-build-an-explicit-checkpoint-322). `TASTE_PROFILE_BUILD_THROTTLING_SLEEP_SECONDS` can space out periods to stay under a quota.
- **One build per profile.** A lease with a fencing token ([Leases and fencing tokens](../system-design/leases-and-fencing-tokens.md)). `TASTE_PROFILE_BUILD_LEASE_MINUTES` (15 by default) must outlast the slowest period, retries and throttling sleep included.
- **Written in the user's language.** The era labels, the archetypes, the insights and the summary come in the user's `locale` (English, French or Spanish), the names of artists and tracks and the tags untranslated. A change of locale leaves the profiles built before it in their language until rebuilt: the language is a parameter of the build, not of its logic, so it changes no `logic_version` (#504).
- **Reproducibility metadata.** `logic_version` (currently `v2.6`, the code dating the eras) and, in `profiler_metadata`, the gateway and the settings of each step (model, fallbacks, reasoning effort, max tokens, temperature) are stored with the profile.

## Advisor: guided discovery

Discovery takes two calls per round. The model is asked for **artists**, and only then for tracks, chosen among the
real catalogue tracks of those artists: models know niche artists far better than their discographies, so asked for
titles they invented some and kept to the genre's canon (the measure behind this choice:
[Discovery: from titles to artists](../product/discovery-by-artists.md)).

**Step 1, artists** (`get_discovery_artists`, usage step `advisor_artists`). It returns a `DiscoveryArtistStrategy`:
a reasoning paragraph, a strategy label, the artists each with the `sound` wanted from them for this playlist (era,
mood, texture), a confidence score and a `requested` flag, and a short playlist title. Its prose comes in the user's
`locale`, except that title, kept in English: a title translated often sounds off, and the user can give
their own. The prompt adds that the language it writes in never favours artists who sing in it (#504). The prompt is
assembled in
[`advisors/openrouter/client.py`](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/advisors/openrouter/client.py),
as a system message (the role and rules) and a user message (the session's focus and prompt), from:

| Input | Source | Purpose |
|---|---|---|
| Profile summaries | Archetype, core identity, current vibe, behavioural traits and era timeline rendered by pure helpers in `domain/utils/taste.py` | Who the listener is |
| Risk calibration | Derived from the `openness` and `adventurousness` traits: both below 0.4 means stay in the comfort zone, either above 0.7 means push into adjacent territory | How far to stray |
| Focus strategy | `expansion`, `roots_revival` or `cultural_bridge`, only the chosen one is described (`expansion` by default without a prompt, none with one); the last two interpolate the oldest and current era labels from the profile | What kind of discovery |
| Prompt | Optional CLI argument | Per-session steering: the playlist theme, in the user's words. With a prompt, a rule says what it settles over the profile: the sound it implies (a calm genre sets aside a high-energy trait), and the artists when it names a genre with its own sound; a language counts only when stated, and the profile's languages no longer break ties among the artists (#184). The profile keeps the rest, and a prompt implying no sound ("US rap") is answered from the profile alone (#177). An artist the prompt names is either the request ("tracks of Artist X I don't know": suggested with `requested` set, even if covered, and alone when the prompt names only artists) or a sound reference ("sounds like Artist X": kept out) (#200) |
| Exclusion list | The artists asked in earlier rounds of the same run | Other artists in the next round |
| Blacklist | Blacklisted artists and tracks | Hard "never suggest" |
| Liked tracks | Tracks rated 7 or more, at most 200, highest first; not filtered on the prompt | Concrete taste anchors beyond statistics |
| Disliked tracks | Tracks rated 2 or less, lowest first, then the [rejected tracks](data-model.md#track-and-its-plays), most skipped first: at most 50 in all (`DISCOVERY_DISLIKED_SCORE_THRESHOLD`, `DISCOVERY_DISLIKED_TRACKS_LIMIT`) | What to steer away from, beyond the blacklist |
| Covered artists | The primary artists the user owns the most tracks of, with their track count, at most 100 (`DISCOVERY_COVERED_ARTISTS_LIMIT`, 0 sends none) | A coverage, not a preference (plays and scores do not count, as the known-tracks filter drops any track of the library): a rare deep cut is welcome, most picks should come from other artists, unless the prompt asks for one of them |

**Between the calls, no LLM.** For each artist, the provider is searched by artist only
(`DISCOVERY_ARTIST_TRACKS_PAGES` pages of 10 on Spotify, the first ones holding only 5 with no track skipped, #203). A
requested artist gets a catalogue search instead (`search_artist_catalogue`): the plain search ranks by popularity, so
its first pages hold the tracks the user knows, and one query is capped around 250 tracks. Spotify's adapter runs one
`artist:"X" year:<range>` search per release year range (one range before 1980, decades, then 5-year ranges up to the
current year), `DISCOVERY_REQUESTED_ARTIST_TRACKS_PAGES` pages each, `SPOTIFY_SEARCH_CONCURRENCY` at a time. Measured
on an artist with 172 tracks in the library: 290 distinct tracks of theirs and 98 unknown to the user, against 217 and
34 for 30 pages of the plain search. Then a [strict match](#strict-artist-match) keeps the tracks crediting that
exact artist, and the tracks already in the library, blacklisted, or kept by an earlier round are dropped. A search the
provider rejects as malformed skips that artist with a warning instead of ending the run.

**Step 2, picks** (`pick_discovery_tracks`, usage step `advisor_picks`). The model gets the strategy of step 1, each
artist with its wanted sound, and the remaining tracks as `id | title | album | album release year`, then answers with
ids, a fit score and a macro genre (`GenreTag` L1). The ids are short numbers given in the prompt: the adapter maps them
back to the candidates and drops any other, so a title cannot be invented. The prompt asks to judge a track by its sound
(the artist's style on that album, in that year), never by its words, and to leave out a track it cannot place: seeing
only titles, the model had picked tracks whose title echoed the theme. A requested artist is marked in the list: no
per-artist limit for them, and their original tracks only (no remix, live or re-recording of a track the user likely
knows). The profile is not sent again: the strategy carries the intent, and the call stays cheap. The macro genre of the
picks kept, in `discover` as in `explore`, gives the playlist its `dominant_genre`, the colour a client shows it in,
right at its creation: its tracks may wait for the enrichment, and the genre is never written to the catalogue, whose
genres stay the enricher's, tiered.

**Exploration, no step 1** (`playlist explore`, `pick_exploration_tracks`, usage step `advisor_exploration_picks`).
The artists are the user's favourites, drawn without an LLM call: `rank_favourite_artists`
(`application/utils/discovery.py`) ranks the primary artists rated at or above the user's mean first, by Bayesian
average then plays, then the never-rated ones by plays. Their catalogue is searched as a requested artist's, and their
tracks stay capped per artist. With no strategy, the picks prompt says they are the user's favourites, lists under each
one up to 5 of the user's best-rated tracks of theirs (from the liked tracks above, so an artist ranked by plays alone
may have none), and asks for original tracks only, leaving out the artist's hits: the first measured runs picked
them, unknown to the library but likely heard (#208). With no artists step to name the playlist, the picks come with a
title, at no extra call. A later round is shown the tracks already kept: its picks go along with them, and its title
covers the whole playlist. The candidate search, the known-tracks filter and the playlist creation are shared with `discover` in `application/services/discovery.py`.

**Quality over quantity** is stated in both prompts: only return an artist or a pick with a confidence of at least
0.7, and return fewer than the limit rather than pad. For the artists it is an instruction to the model; a pick scored
below 0.7 is also dropped in code, as the model returned some anyway (a live version scored 0.0, #208). The fit scores
then rank the picks. The artists whose original tracks are wanted (requested in `discover`, every one in `explore`)
lose their live recordings and medleys before the picks step (`is_live_or_medley`), by title and album. Both responses are constrained by a strict JSON schema and validated
into Pydantic models; the mappers strip control characters from the artist names (an LLM may emit them in place of an
accented letter).

## Strict artist match

A search by artist also returns artists with a close name: `Nova` brings back `Novalee`, and a short or common name
brings back the most popular tracks of other artists. `filter_by_artist` (`application/utils/discovery.py`) keeps a track only when one of its credited
artists *equals* the asked one once normalised (`normalize_text`: ASCII fold, lowercase, punctuation and feature
suffixes removed). Equality, not a fuzzy score: a short name must not match a longer one. In the measure, one asked
artist got 10 search results, all by other artists, and all were rejected.

The tracks picked are sorted by fit score, then capped per artist (`DISCOVERY_MAX_TRACKS_PER_ARTIST`, default 3),
counting every credited artist: the artists of one scene feature on each other's tracks, and a cap on the primary
artist alone let one of them fill the playlist. A requested artist is not capped, nor counted: their tracks are the
playlist itself.

The match is a pure function, deterministic and cheap to test with table-driven cases.

## Enricher: closed vocabularies

Given title and primary artist (nothing else), the enricher returns 2 to 3 genres ordered macro to micro, 2 to 3 moods (1 when a single mood clearly dominates), and the list of 2-letter language codes of the *lyrics* (`locales`, several when the lyrics mix languages, empty for an instrumental or when no signal is reliable) (the prompt explicitly separates lyrics language from artist nationality and lists script and title-vocabulary signals). The prompt lists the allowed values for each field, and the response schema constrains genres and moods to those values with enums. Genres come back as one field per tier (`genre_macro`, `genre_meso`, and `genre_micro`, which may be null), recombined into the track's ordered list, because a single enum of all 166 genres is larger than some providers accept; the response is validated and then **unknown values are dropped** rather than rejected: genres and moods not in `GenreTag` / `MoodTag` are filtered out, and a locale code that is not two letters is dropped from `locales` (duplicates are removed); if every returned code is invalid, `locales` stays `NULL` so the track remains eligible. A track is never written with an empty genres or moods list: the use case skips that field and logs a warning, so the track stays eligible, after a day ([Scheduled enrichment](#scheduled-enrichment)). Dropping keeps a batch usable when the model invents one tag, at the cost of occasionally storing a shorter list. The field set is selectable (`genre`, `mood`, `locale`; the last one fills `locales`) and `--force` re-enriches already-tagged tracks, which is how a taxonomy change is rolled out. The profiler applies the same restriction to the profile: identity keys outside the vocabulary are removed during validation, and mood values are filtered per era.

## Measuring the enricher

```mermaid
flowchart LR
    REF["tracks.yaml"] -- "title, artist" --> LLM["real enricher"] -- "tags" --> SCORE["scores of the run"]
    REF -- "reference tags" --> SCORE
    SCORE --> TABLE["table and cost"]
    SCORE -- "next run" --> LLM
```

An eval gives a score where a test gives a pass or a fail: it says how good the answers of a model are.
`make eval-enricher` sends 100 well-known public tracks to the configured enricher, five times, and scores each run
against reference tags
([`tracks.yaml`](https://github.com/ychab/museflow/blob/main/tests/evals/enricher/tracks.yaml)). It costs money (about
$0.01 a run on the default model), so it never runs in `make test` nor in the CI, and it touches no database.

**When**: before and after a change of the enricher's prompt, model, effort or vocabulary.

```bash
make eval-enricher                                                # the current default
OPENROUTER_ENRICHER__MODEL=openai/gpt-5-nano make eval-enricher   # a candidate
```

**What it scores**, a track without an answer being wrong everywhere but in the mood precision, which only counts the
moods given:

- **Macro and meso**: the share of tracks with the right genre. A track may accept several mesos: a title and an artist
  don't settle rap against trap, for one.
- **Locales**: the share of tracks with exactly the right languages.
- **Moods**: the precision (of the moods given, how many are right) and the recall (of the right moods, how many are
  given). Asking for more moods raises the recall, often at the cost of the precision: read them together.
- **Calls**: more than one in a run means that the reply had to be [self-healed](#self-healing-structured-output).

**Read `Answered` first**: a run that left many tracks out says that the model is unreliable, not that its tags are
wrong, and it skews the mean and the range. Run again until there are five complete runs, and take the range over those.
A `failed` run gave no usable reply: it is billed, left out of the mean and the range, and makes the command exit in
error once the table is printed.

**How to read a gap**: two runs of one model differ about as much as two models do (#164), so a mean alone proves
nothing. Compare the `Min-max` rows: a score moved when its two ranges do not overlap. With five runs on each side,
chance alone separates them less than once in a hundred for a given score. When they overlap, the change made no
difference that this set can show.

Accepted limits: the tracks are famous, so a model knows them better than those of a real library. The default model
gets nearly all their genres and languages right: on those, the set shows a regression, not an improvement, and only
the moods have room for both. The reference tags
were proposed by Claude, the genres then compared with Wikipedia, and are corrected as doubts come up: the moods, which
no source settles, may favour a Claude model. The gap between two runs means something, the score itself does not.

## Scheduled enrichment

```mermaid
flowchart TB
    B["Celery beat, every<br/>ENRICH_SCHEDULE_INTERVAL"] --> R["Each user's 500 most played<br/>tracks without tags"]
    I["History imported"] --> M["The user's 10,000 most played<br/>tracks without tags"]
    P["Discovery or exploration<br/>playlist created"] --> N["Its tracks<br/>without tags"]
    R --> C
    M --> C
    N --> C{"Before each batch:<br/>user's budget left, time left?"}
    C -- no --> S["Stop: the rest waits<br/>for the schedule"]
    C -- yes --> H["Hold the batch:<br/>enrich_retry_at"]
    H --> L["LLM call"]
    L --> W["Write the tags in the catalog,<br/>free the tracks"]
    W --> C
```

Users never start an enrichment: the worker enriches the tracks they bring in at once (#567), and on a schedule, finds
those an outage, a spent budget or an unusable reply left behind (#453).

**A run for the tracks just brought in**, through the API:

- **After an import, the 10,000 most played tracks without tags**: about 1 USD and half an hour, so half of the default
  weekly budget at most.
- **The import ends without waiting for the tags.** Accepted risk (#567): a history playlist made right after may miss
  tracks whose genre is not known yet.
- **A playlist's discovered tracks have no play**: the schedule, the most played first, would reach them last.
- **Nothing checks what is already queued**: a second run on the same tracks finds them held or enriched, and pays
  nothing.
- **Accepted risk: a run lost or cut short is not queued again** (#567): with the broker down, the budget spent or an LLM
  outage, its tracks wait for the schedule, or for `enrich tracks` when it is off.
- **Accepted risk: a large import holds a process of the batch worker** (#567), two by default
  (`MUSEFLOW_WORKER_CONCURRENCY`): two at once make the next import or taste build wait.

**A scheduled run:**

- **500 tracks at most per user and round**, about 0.05 USD: the rounds go through the whole library in the end, without
  using up the budget the playlists need.
- **Off by default**: a `make up` or a `backup-import` never starts paid calls.

**Every run:**

- **Who pays: the user whose run it is**, within their LLM budget, checked before each batch: a spent budget stops
  nobody else's run. The tags go to the shared catalog, so a track is paid once. One budget for everyone
  would let one user importing forged histories spend it for the others (#571).
- **Accepted risk: the first listener of a track pays for the next ones** (#571), 1 USD at most for 10,000 tracks.
- **The most played first.** The history import keeps the play count on the user's track, and an index in the ranking's
  order (`user_id, played_count DESC, track_id`) spares the sort (#483).
- **A batch holds its tracks** (`museflow_track.enrich_retry_at`) before the call: two listeners' runs, or a run and
  `enrich tracks`, never pay the same track ([A work queue in the database](../system-design/work-queue-in-the-database.md)).
  A track left without an answer stays held for a day, so that it is not paid again at each run; an outage of the LLM
  frees the batch at once.
- **A run ends well before the consumer timeout** of the batch queue: no batch starts after one hour.

## Resilience

Each failure goes to the layer that can fix it: the HTTP retries, `@self_heal`, or a stop of the run, for the whole
run or one batch ([Retries](../system-design/retries.md#the-llm-calls-each-failure-to-its-layer)).

An OpenRouter rejection is logged as a warning, without traceback, and its message carries the cause: OpenRouter's message, followed by the upstream provider's own error (`error.metadata.raw`, cut to 300 characters) when there is one, since OpenRouter's message alone is often a generic "Provider returned error". A 401 adds a hint to check `OPENROUTER_API_KEY`. The input flagged by moderation (`metadata.flagged_input`) is never surfaced.

### Self-healing structured output

```python
@self_heal()
async def _complete[T: BaseModel](self, messages, /, *, response_model, schema, llm, adapter) -> T:
    ...
    return parse_completion(envelope, response_model, adapter)
```

`parse_completion` turns the reply into the response model or raises `LLMResponseError` with a failure kind. `@self_heal` ([source](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/common/llm/self_heal.py)) wraps the call: on a self-healable failure it appends two turns to the conversation, the model's own invalid text (role `assistant`) and a user message `Your previous response is invalid: <detail>. Return only the corrected JSON conforming to the schema.`, and calls again, for at most `OPENROUTER_VALIDATION_MAX_RETRIES` extra attempts (default 2, so up to 3 calls). Exhaustion logs an error and re-raises. A recovery logs a warning. With strict schemas enforced by the provider, these failures should become rare: `museflow.llm.self_heal` counts each outcome per step ([Observability](observability.md)).

It is a decorator, in the spirit of tenacity's `@retry`, so it can be removed with no other change, and it sits right under `complete`, the one method the three adapters share, which counts an error only once the self-healing gave up ([Observability](observability.md)). It was introduced in commit `a8ad2dc`, on the Gemini adapters, and moved to the OpenRouter client unchanged.

## Cost tracking

OpenRouter returns a `usage` object with every non-streaming completion, with no request parameter needed:
`prompt_tokens`, `completion_tokens` (reasoning included), `completion_tokens_details.reasoning_tokens` and `cost`, in
OpenRouter credits (1 credit is 1 USD).

`OpenRouterClient.complete` reads it from each reply and adds it to an `LLMUsageMeter`
([source](https://github.com/ychab/museflow/blob/main/museflow/infrastructure/adapters/common/llm/usage.py)), with the
time the reply took. The meter sums the calls, tokens, cost and time per step and model:

- **Step**: `advisor_artists`, `advisor_picks`, `advisor_exploration_picks`, `enricher`, or `profiler segment`, `profiler merge`,
  `profiler reflect`, so a run shows what each phase costs.
- **Model**: the one OpenRouter actually used, which differs from the configured one when a fallback served the call.
- **Reasoning effort**: the step's `REASONING_EFFORT`, always sent. A step keeps one setting through a run, so it is
  recorded with the step and model, not as a key of its own: two runs of one model at two efforts can then be
  compared. The table printed at the end of a command has an `Effort` column, and `llm usage --by model --by effort`
  splits a model per effort.
- **What counts**: every reply, added before it is parsed. A self-healing retry and an unusable reply count too,
  since they are billed. A rejected request (4xx, 503) or a rate-limited one returns no usage and counts nothing.
- **Time**: from sending the request to receiving the reply, transient retries and rate-limit waits included: the time
  the step actually waited, to weigh a cheaper model against a slower one.

The entrypoint, a CLI command or a worker task, creates the meter and passes it down to the client through the
wiring. A worker task logs what its job spent. The CLI's `taste build`, `playlist discover`, `playlist explore` and
`enrich tracks` print it as a last table: one row per step and model, then the total, followed
by the elapsed time of the whole command. Being created when the command starts, the meter times it too: the LLM
calls plus the database work and the throttling sleeps. That wall-clock time is printed only, never saved: a resumed
build spans two runs, and the LLM time is the one worth comparing. They print it whatever the outcome, including after a paused build, an aborted enrichment or a failed discovery, because
those calls were paid too. The table is skipped when no call was made.

The same totals are saved to `museflow_llm_usage`, one row per step and model, under a `run_id` shared by the rows of
the run ([Data model](data-model.md#llm-usage)). They are saved batch by batch (#312), so a process killed mid-run
(a worker out of memory, a redeploy) leaves what its batches were billed recorded, and the sums never undercount:

```mermaid
flowchart TB
    CALL["LLM call of a batch"] --> POP["pop_usages()"]
    POP --> OK{"batch kept?"}
    OK -- yes --> TX["one block: the batch's rows + its usage"]
    OK -- no --> ALONE["its own block: the usage alone"]
    REST["finally: the rest, e.g. an aborted batch"] --> REC["its own block, a failure logged"]
```

The meter keeps two sums: the whole run, which the CLI prints, and what was not popped yet. The advisor, profiler and
enricher ports hand the latter over with `pop_usages()`, which empties it: what a use case popped never comes back, so
no call counts twice. Each batch adds what it popped to the rows of its run (`bulk_accumulate`, an upsert that sums),
through the application service `LLMUsageService` (`application/services/llm_usage.py`):

- `EnrichTracksUseCase` saves a batch's cost with its tracks, in one block; a failed batch, paid all the same, alone;
- `BuildTasteProfileUseCase` saves a period's cost (segment and merge) with its checkpoint, the reflection's with the
  profile, and links the rows to the profile;
- `CreateDiscoveryPlaylistUseCase` and `CreateExplorationPlaylistUseCase` save an attempt's cost once its advisor
  calls are done, alone (#318): the playlist does not exist yet. The block that saves the playlist links the rows of
  the run to it (`link_playlist`).

What is left in a `finally:` block (an aborted batch or attempt) is saved in a transaction of its own, and saving
it never hides the outcome: a failure is logged and the use case goes on with its own result or error. Accepted risk:
a reply received but not yet committed is lost with its batch when the process dies or the block rolls back; one
batch at most.

Through the API, a paid job is refused once the user's spend reaches their budget:
[A paid job is capped by the user's budget](api-and-workers.md#a-paid-job-is-capped-by-the-users-budget).

`museflow llm usage` reads them back for one user, or for all of them
([`llm`](../user-guide/cli/commands/llm.md)). The total has a query of its own, where a run spread over several groups
counts once.
