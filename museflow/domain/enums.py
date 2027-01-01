from enum import IntFlag
from enum import StrEnum


class TrackSource(IntFlag):
    HISTORY = 1
    DISCOVERY = 2


class MusicProvider(StrEnum):
    SPOTIFY = "spotify"


class DiscoveryFocus(StrEnum):
    EXPANSION = "expansion"
    ROOTS_REVIVAL = "roots_revival"
    CULTURAL_BRIDGE = "cultural_bridge"


class PlaylistType(StrEnum):
    DISCOVERY = "discovery"  # `playlist discover`: tracks of new artists, picked by the advisor
    HISTORY = "history"  # `playlist history`: persisted "best of"
    EXPLORE = "explore"  # `playlist explore`: unknown tracks of the favourite artists, picked by the advisor


class Verdict(StrEnum):
    # What the user thinks of a generated playlist as a whole; a track has a rating instead
    UP = "up"
    DOWN = "down"


class VerdictReason(StrEnum):
    # Why a verdict is down, each one pointing at another part of the generation
    ALREADY_KNOWN = "already_known"  # the user knows the tracks: the known-tracks filter
    OFF_TOPIC = "off_topic"  # not what was asked: the prompt or the focus
    TOO_REPETITIVE = "too_repetitive"  # the same artists or sounds: the variety of the picks
    NOT_MY_TASTE = "not_my_taste"  # the taste profile


class EnrichField(StrEnum):
    GENRE = "genre"
    MOOD = "mood"
    LOCALE = "locale"  # (ISO 639-1)


class EnrichStopReason(StrEnum):
    BUDGET = "budget"  # the user spent their budget of a period
    DEADLINE = "deadline"  # the run reached the end it was given


class MoodTag(StrEnum):
    ENERGETIC = "energetic"  # high energy, driving tempo
    CHILL = "chill"  # relaxed, low-key
    MELANCHOLIC = "melancholic"  # sad, bittersweet, nostalgic
    UPBEAT = "upbeat"  # positive, feel-good
    AGGRESSIVE = "aggressive"  # intense, confrontational
    ROMANTIC = "romantic"  # love, tenderness
    FOCUS = "focus"  # concentration, minimal distraction
    PARTY = "party"  # dancefloor, social
    INTROSPECTIVE = "introspective"  # reflective, inward
    EUPHORIC = "euphoric"  # elation, peak emotion
    PEACEFUL = "peaceful"  # calm, serene
    DARK = "dark"  # moody, ominous, heavy


class TrackOrderBy(StrEnum):
    CREATED_AT = "created_at"
    UPDATED_AT = "updated_at"
    PLAYED_AT_LAST = "played_at_last"
    PLAYED_AT_FIRST = "played_at_first"
    PLAYED_COUNT = "played_count"
    SCORE = "score"
    ARTIST = "artist"  # the primary artist, first of the track's artists
    RANDOM = "random"

    @property
    def nullable(self) -> bool:
        """True for nullable columns — NULLs are sorted last in both ASC and DESC."""
        return self in (
            TrackOrderBy.PLAYED_AT_LAST,
            TrackOrderBy.PLAYED_AT_FIRST,
            TrackOrderBy.SCORE,
            TrackOrderBy.ARTIST,  # a track may have no artist
        )


class TasteProfileStatus(StrEnum):
    BUILDING = "building"
    FINISHED = "finished"


class JobKind(StrEnum):
    """What a background job runs: at most one job of each kind runs per user at a time."""

    TRACK_HISTORY_IMPORT = "track_history_import"  # the streaming history import
    TASTE_BUILD = "taste_build"  # the build of a taste profile: paid LLM periods, then a reflection
    PLAYLIST_DISCOVERY_CREATE = "playlist_discovery_create"  # a discovery playlist: paid advisor attempts
    PLAYLIST_EXPLORATION_CREATE = "playlist_exploration_create"  # an exploration playlist: paid advisor attempts
    PLAYLIST_HISTORY_CREATE = "playlist_history_create"  # a playlist of the history tracks: free


class JobStatus(StrEnum):
    PENDING = "pending"  # recorded, its task waits in the queue
    RUNNING = "running"  # taken by a worker
    DONE = "done"  # finished, with its result
    FAILED = "failed"  # stopped for good, with its error


class JobErrorCode(StrEnum):
    """Why a job failed, stable for a client to switch on: one per expected error, then the catch-alls."""

    USER_NOT_FOUND = "user_not_found"  # the user was deleted while the job waited
    LLM_BUDGET_EXCEEDED = "llm_budget_exceeded"  # the LLM budget of a period is spent, until `retry_at`
    RATE_LIMITED = "rate_limited"  # a provider or LLM rate limit refused a call, past its retries
    PROVIDER_NOT_CONNECTED = "provider_not_connected"  # the user has no token for the provider
    ARCHIVE_INVALID = "archive_invalid"  # the uploaded zip can't be read, or goes beyond a cap
    HISTORY_FILES_NOT_FOUND = "history_files_not_found"  # the zip holds no streaming history file
    HISTORY_INVALID_FORMAT = "history_invalid_format"  # a history file is not in Spotify's format
    TASTE_BUILD_PAUSED = "taste_build_paused"  # the profiler failed: the periods done are kept
    TASTE_BUILD_FAILED = "taste_build_failed"  # the profiler answered nothing usable
    TASTE_BUILD_IN_PROGRESS = "taste_build_in_progress"  # another build of the profile runs
    TASTE_PROFILE_NOT_FOUND = "taste_profile_not_found"  # the profile named was deleted
    TASTE_PROFILE_NOT_READY = "taste_profile_not_ready"  # the profile named is not built yet
    TASTE_PROFILE_RATED_ONLY_MISMATCH = "taste_profile_rated_only_mismatch"  # resumed with the other track scope
    TASTE_NO_SEED = "taste_no_seed"  # no track to build the profile from
    DISCOVERY_NO_NEW_TRACKS = "discovery_no_new_tracks"  # every track found is already known
    DISCOVERY_STRATEGY_FAILED = "discovery_strategy_failed"  # the advisor gave no usable search strategy
    PLAYLIST_NO_TRACKS = "playlist_no_tracks"  # no track matched the playlist's filters
    STALLED = "stalled"  # its attempts stopped their heartbeat: failed by the sweeper
    UNAVAILABLE = "unavailable"  # the database, the storage or the network stayed unreachable past the retries
    UNEXPECTED = "unexpected"  # a bug: the logs hold the traceback


class LLMOperation(StrEnum):
    TASTE_BUILD = "taste_build"  # `taste build`: segment, merge and reflect steps
    DISCOVER = "discover"  # `playlist discover`: advisor calls
    ENRICH = "enrich"  # `enrich tracks`: enricher batches
    EXPLORE = "explore"  # `playlist explore`: advisor calls


class LLMBudgetPeriod(StrEnum):
    # A calendar period over which a user's LLM spend is capped, in UTC
    DAY = "day"  # from 00:00
    WEEK = "week"  # the ISO week, from Monday 00:00


class EmailTokenPurpose(StrEnum):
    # What the link of an email proves, once its owner opens it
    REGISTRATION = "registration"  # the address of an account to create is the registrant's
    PASSWORD_RESET = "password_reset"  # the owner of an account's address may choose its new password
    EMAIL_CHANGE = "email_change"  # the new address an account asked for is its owner's


class Locale(StrEnum):
    # A language the app writes to a user in, its emails and the prose of the LLM. Not a track's language
    # (`LocaleCode`), which can be any
    EN = "en"
    FR = "fr"
    ES = "es"


class RateLimitScope(StrEnum):
    # What a shared rate limit counts, per subject; the value is part of the Redis key
    LOGIN_EMAIL_IP = "login:email_ip"  # failed logins of one email from one address: the strict limit
    LOGIN_EMAIL = "login:email"  # failed logins of one email from any address: a loose limit, against a botnet
    LOGIN_IP = "login:ip"  # failed logins from one address, whatever the email
    LOGIN_GOOGLE_IP = "login_google:ip"  # logins with Google from one address, successes included: each calls Google
    EMAIL_IP = "email:ip"  # emails asked from one client address, whatever the route (registration, reset)
    EMAIL_RECIPIENT = "email:recipient"  # emails sent to one address, whatever the route and whoever asks
    ACCOUNT_CHANGE_USER = (
        "account_change:user"  # wrong current passwords of one user, to change or delete their account
    )
    PROVIDER_SPOTIFY = "provider:spotify"  # calls to the Spotify Web API, which limits the application (its client ID)


class ProgressStep(StrEnum):
    # A step of a long-running flow, announced to the progress display before it runs
    DISCOVERY_ARTISTS = "discovery_artists"  # the advisor suggests artists for the request
    DISCOVERY_SEARCH = "discovery_search"  # the catalogue is searched for their tracks the user does not know
    DISCOVERY_PICKS = "discovery_picks"  # the advisor picks among those tracks
    PLAYLIST_CREATE = "playlist_create"  # the playlist is created on the provider, then saved
    ENRICH_TRACKS = "enrich_tracks"  # the tracks are sent to the enricher, batch by batch
    TASTE_PERIODS = "taste_periods"  # one LLM segment per listening period, merged into the profile so far
    TASTE_REFLECT = "taste_reflect"  # the final psychographic reflection on the merged profile
    HISTORY_READ = "history_read"  # the streaming history files are parsed
    HISTORY_SAVE = "history_save"  # the tracks and their plays are saved, chunk by chunk


class ReasoningEffort(StrEnum):
    # How much an LLM step thinks before answering (OpenRouter `reasoning.effort`); unset: the provider's default
    NONE = "none"  # Reasoning disabled
    MINIMAL = "minimal"  # ~10% of max_tokens spent on reasoning
    LOW = "low"  # ~20%
    MEDIUM = "medium"  # ~50%
    HIGH = "high"  # ~80%
    XHIGH = "xhigh"  # ~95%
    MAX = "max"  # ~95%, the model's ceiling


class LLMUsageGroupBy(StrEnum):
    OPERATION = "operation"  # the command that paid: taste build, discover, explore, enrich
    MODEL = "model"  # the model OpenRouter actually served, fallbacks included
    EFFORT = "effort"  # the reasoning effort asked for the step
    STEP = "step"  # the pipeline step: advisor, enricher, profiler segment / merge / reflect
    MONTH = "month"  # the calendar month of the run, in UTC
    PROFILE = "profile"  # the taste profile the run built or used; across users, prefixed with the user's email
    USER = "user"  # the user's email: the overview across users
    RUN = "run"  # one command run, shown by its start, oldest first


class PlaylistQualityGroupBy(StrEnum):
    MODEL = "model"  # each model that worked on the playlist, fallbacks included: it counts in all of them
    FOCUS = "focus"  # discovery only
    TYPE = "type"  # discovery or explore


class PlaylistHistoryOrderBy(StrEnum):
    PLAYED_COUNT = "played_count"  # Sort by how many times the track was played
    SCORE = "score"  # Sort by the track's rating score


class SortOrder(StrEnum):
    ASC = "asc"
    DESC = "desc"


class SourceFilter(StrEnum):
    ALL = "all"  # every track, whatever its source
    HISTORY = "history"  # tracks from the imported listening history
    DISCOVERY = "discovery"  # tracks suggested by a discovery playlist


class RankingSortBy(StrEnum):
    # A ranking groups tracks: by artist or by tag
    TRACK_COUNT = "track_count"  # Raw breadth: distinct tracks in the group
    PLAYS_COUNT = "plays_count"  # Raw depth: total plays across the group's tracks
    RATE_AVG = "rate_avg"  # Raw quality: simple average of the group's track ratings
    QUALITY = "quality"  # Smoothed quality: confidence-weighted average, small samples pulled toward the mean
    OVERALL = "overall"  # Blended ranking: breadth x depth x smoothed quality (default sort)


class TrackSortBy(StrEnum):
    SCORE = "score"  # the track's rating, highest first
    PLAYED_COUNT = "played_count"  # how many times the track was played, most first


class GenreTier(StrEnum):
    MACRO = "macro"  # broad umbrella, first genre of a track (e.g. rock)
    MESO = "meso"  # subgenre, second genre (e.g. post-rock)
    MICRO = "micro"  # specific variant, third genre when the track has one

    @property
    def position(self) -> int:
        """Index of the tier in `Track.genres`, ordered [macro, meso, micro?]."""
        return list(GenreTier).index(self)


class GenreTag(StrEnum):
    # ── L1 Macro (broad umbrella) ────────────────────────────────────────────
    HIP_HOP = "hip-hop"  # umbrella for rap, trap, drill, lo-fi
    ELECTRONIC = "electronic"  # house, techno, dnb, trance, dubstep
    ROCK = "rock"  # indie, punk, alt, grunge, post-rock, prog
    POP = "pop"  # synth-pop, electro-pop, dance-pop, k-pop
    RNB = "r-n-b"  # contemporary r&b, neo-soul, funk, trap-soul
    JAZZ = "jazz"  # fusion, bebop, nu-jazz, smooth
    CLASSICAL = "classical"  # baroque, romantic era, contemporary classical
    REGGAE = "reggae"  # roots, dancehall, dub
    COUNTRY = "country"  # outlaw, bluegrass, americana
    LATIN = "latin"  # reggaeton, salsa, cumbia, bossa-nova
    METAL = "metal"  # heavy, black, death, nu, thrash, doom
    FOLK = "folk"  # indie-folk, acoustic-folk, singer-songwriter
    WORLD = "world"  # afrobeats, arabic, balkan, celtic
    # ── L2 Meso (subgenre) ───────────────────────────────────────────────────
    # hip-hop
    RAP = "rap"
    TRAP = "trap"
    DRILL = "drill"
    BOOM_BAP = "boom-bap"
    LO_FI_HIP_HOP = "lo-fi hip-hop"
    # electronic
    HOUSE = "house"
    TECHNO = "techno"
    DRUM_AND_BASS = "drum-and-bass"
    AMBIENT_ELECTRONIC = "ambient-electronic"
    TRANCE = "trance"
    DUBSTEP = "dubstep"
    # rock
    INDIE_ROCK = "indie-rock"
    ALTERNATIVE_ROCK = "alternative-rock"
    PUNK = "punk"
    HARD_ROCK = "hard-rock"
    GRUNGE = "grunge"
    POST_ROCK = "post-rock"
    PROGRESSIVE_ROCK = "progressive-rock"
    PSYCHEDELIC_ROCK = "psychedelic-rock"
    # pop
    SYNTH_POP = "synth-pop"
    ELECTRO_POP = "electro-pop"
    DANCE_POP = "dance-pop"
    INDIE_POP = "indie-pop"
    K_POP = "k-pop"
    # r-n-b
    CONTEMPORARY_RNB = "contemporary-r-n-b"
    NEO_SOUL = "neo-soul"
    FUNK = "funk"
    TRAP_SOUL = "trap-soul"
    # jazz
    JAZZ_FUSION = "jazz-fusion"
    SMOOTH_JAZZ = "smooth-jazz"
    BEBOP = "bebop"
    NU_JAZZ = "nu-jazz"
    # classical
    BAROQUE = "baroque"
    ROMANTIC_ERA = "romantic-era"  # not "romantic", the mood
    CONTEMPORARY_CLASSICAL = "contemporary-classical"
    # reggae
    ROOTS_REGGAE = "roots-reggae"
    DANCEHALL = "dancehall"
    DUB = "dub"
    # country
    OUTLAW_COUNTRY = "outlaw-country"
    FOLK_COUNTRY = "folk-country"
    BLUEGRASS = "bluegrass"
    # latin
    REGGAETON = "reggaeton"
    SALSA = "salsa"
    CUMBIA = "cumbia"
    BOSSA_NOVA = "bossa-nova"
    LATIN_POP = "latin-pop"
    FLAMENCO = "flamenco"
    # metal
    HEAVY_METAL = "heavy-metal"
    BLACK_METAL = "black-metal"
    DEATH_METAL = "death-metal"
    NU_METAL = "nu-metal"
    THRASH_METAL = "thrash-metal"
    DOOM_METAL = "doom-metal"
    # folk
    INDIE_FOLK = "indie-folk"
    ACOUSTIC_FOLK = "acoustic-folk"
    SINGER_SONGWRITER = "singer-songwriter"
    # world
    AFROBEATS = "afrobeats"
    ARABIC = "arabic"
    BALKAN = "balkan"
    CELTIC = "celtic"
    # ── L3 Micro (specific variant / style) ──────────────────────────────────
    # rap
    AFRO_RAP = "afro rap"  # rap from African diaspora (Hamza, Freeze Corleone, Gazo)
    CLOUD_RAP = "cloud rap"  # ethereal, hazy production (A$AP Rocky, SpaceGhostPurrp)
    MELODIC_RAP = "melodic rap"  # singing + rapping hybrid (Juice WRLD, Rod Wave)
    CONSCIOUS_RAP = "conscious rap"
    GANGSTA_RAP = "gangsta rap"
    MUMBLE_RAP = "mumble rap"
    # trap
    PHONK = "phonk"
    PLUGG = "plugg"
    RAGE_TRAP = "rage trap"
    SAD_TRAP = "sad trap"
    # drill
    UK_DRILL = "uk drill"
    NY_DRILL = "ny drill"
    CHICAGO_DRILL = "chicago drill"
    # boom-bap
    EAST_COAST_RAP = "east coast rap"
    GOLDEN_AGE = "golden age hip-hop"
    # lo-fi hip-hop
    LO_FI_BEATS = "lo-fi beats"
    LO_FI_JAZZ_HOP = "lo-fi jazz hop"
    # house
    DEEP_HOUSE = "deep house"
    TECH_HOUSE = "tech house"
    AFRO_HOUSE = "afro house"
    PROGRESSIVE_HOUSE = "progressive house"
    TROPICAL_HOUSE = "tropical house"
    FUTURE_HOUSE = "future house"
    # techno
    INDUSTRIAL_TECHNO = "industrial techno"
    MINIMAL_TECHNO = "minimal techno"
    MELODIC_TECHNO = "melodic techno"
    HARD_TECHNO = "hard techno"
    # drum-and-bass
    LIQUID_DNB = "liquid dnb"
    NEUROFUNK = "neurofunk"
    JUMP_UP = "jump up"
    # ambient-electronic
    DARK_AMBIENT = "dark ambient"
    CHILLWAVE = "chillwave"
    VAPORWAVE = "vaporwave"
    # trance
    PSYTRANCE = "psytrance"
    PROGRESSIVE_TRANCE = "progressive trance"
    UPLIFTING_TRANCE = "uplifting trance"
    # dubstep
    FUTURE_BASS = "future bass"
    BROSTEP = "brostep"
    # indie-rock
    SHOEGAZE = "shoegaze"
    EMO = "emo"
    MATH_ROCK = "math rock"
    # punk
    HARDCORE_PUNK = "hardcore punk"
    POST_PUNK = "post-punk"
    POP_PUNK = "pop-punk"
    GARAGE_PUNK = "garage punk"
    # post-rock
    CINEMATIC_ROCK = "cinematic rock"
    # progressive-rock
    ART_ROCK = "art rock"
    KRAUTROCK = "krautrock"
    # synth-pop
    DARKWAVE = "darkwave"
    NEW_WAVE = "new wave"
    DREAM_POP = "dream pop"
    # electro-pop
    HYPERPOP = "hyperpop"
    BEDROOM_POP = "bedroom pop"
    # dance-pop
    DISCO_POP = "disco pop"
    NU_DISCO = "nu disco"
    # indie-pop
    CHAMBER_POP = "chamber pop"
    # k-pop
    KPOP_GROUP = "kpop group"
    KPOP_SOLO = "kpop solo"
    # contemporary-r-n-b
    ALT_RNB = "alt r-n-b"
    QUIET_STORM = "quiet storm"
    # neo-soul
    SOUL_JAZZ = "soul jazz"
    ACOUSTIC_SOUL = "acoustic soul"
    # funk
    G_FUNK = "g-funk"
    P_FUNK = "p-funk"
    # jazz
    ECM_JAZZ = "ecm jazz"
    HARD_BOP = "hard bop"
    COOL_JAZZ = "cool jazz"
    JAZZ_HOP = "jazz hop"
    SPIRITUAL_JAZZ = "spiritual jazz"
    # classical
    MINIMALIST = "minimalist"
    NEO_CLASSICAL = "neo-classical"
    # reggae
    LOVERS_ROCK = "lovers rock"
    AFRO_DANCEHALL = "afro dancehall"
    # latin
    LATIN_TRAP = "latin trap"
    SALSA_ROMANTICA = "salsa romantica"
    TIMBA = "timba"
    POP_EN_ESPANOL = "pop en español"
    BALADA = "balada"
    FLAMENCO_NUEVO = "flamenco nuevo"
    # metal
    STONER_METAL = "stoner metal"
    SLUDGE_METAL = "sludge metal"
    ATMOSPHERIC_BLACK = "atmospheric black metal"
    SYMPHONIC_METAL = "symphonic metal"
    MELODIC_DEATH = "melodic death metal"
    FUNERAL_DOOM = "funeral doom"
    RAP_METAL = "rap metal"
    # folk
    FREAK_FOLK = "freak folk"
    AMERICANA_FOLK = "americana folk"
    # world
    AFROPOP = "afropop"
    AFRO_FUSION = "afro fusion"
    KHALEEJI = "khaleeji"
    NORTH_AFRICAN = "north african"
    LEVANT_POP = "levant pop"
