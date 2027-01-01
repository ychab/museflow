from typing import Final

from museflow.domain.enums import GenreTag

OAUTH_STATE_TTL_SECONDS: Final[int] = 60 * 10

# Where an uploaded streaming history waits for its import: one prefix per job (`history/<job_id>`)
HISTORY_UPLOAD_PREFIX: Final[str] = "history"

# A device's push subscription. The endpoint, in ASCII, one byte a character, fits in the unique key's entry (~2.7 kB)
PUSH_ENDPOINT_MAX_LENGTH: Final[int] = 2_048
# Its keys, in unpadded base64url: an uncompressed point of the P-256 curve (65 bytes), and 16 bytes
PUSH_P256DH_LENGTH: Final[int] = 87
PUSH_AUTH_LENGTH: Final[int] = 22

# Who a user is at an identity provider (OpenID Connect bounds the subject to 255 ASCII characters)
USER_IDENTITY_ISSUER_MAX_LENGTH: Final[int] = 255
USER_IDENTITY_SUBJECT_MAX_LENGTH: Final[int] = 255

# The settings a client keeps on an account: far above the few it has, low enough to be read with every request
CLIENT_SETTINGS_MAX: Final[int] = 32
CLIENT_SETTING_KEY_MAX_LENGTH: Final[int] = 64
CLIENT_SETTING_VALUE_MAX_LENGTH: Final[int] = 100

# A cover shown at 44 CSS pixels in a list takes three times as many on most phones: a smaller image looks blurred
ALBUM_COVER_SMALL_MIN_WIDTH: Final[int] = 132

# A fingerprint compares this many normalized characters of a name at most: the transliteration can make a name ten
# times longer (a chess symbol gives a dozen letters), and a fingerprint, stored and indexed, needs a bounded size
NORMALIZED_TEXT_MAX_LENGTH: Final[int] = 512

# The name of a track, of its album or of one of its artists. Under its index entry (~2.7 kB) at 4 bytes a character,
# past which PostgreSQL fails the whole save
TRACK_NAME_MAX_LENGTH: Final[int] = 512
# An ID at a provider (a track, a playlist): far above the few dozen characters a provider uses
PROVIDER_ID_MAX_LENGTH: Final[int] = 512
# The artists a track credits, the primary one and its featurings: rarely more than a handful
TRACK_ARTISTS_MAX: Final[int] = 20
# The IDs a track gathers at the providers, one per release merged into it (single, album, remaster): far above the
# handful a song has
TRACK_PROVIDER_LINKS_MAX: Final[int] = 100
# Two normalized texts and a separator, in ASCII: one byte a character, so it fits in the unique key's entry (~2.7 kB)
TRACK_FINGERPRINT_MAX_LENGTH: Final[int] = 2_048

TRACK_SCORE_MIN: Final[int] = 0
TRACK_SCORE_MAX: Final[int] = 10

# A listen counts as a play from this long on, in milliseconds: long enough that a track left running because the
# listener's hands were busy is not taken for a liked one
TRACK_PLAY_MIN_MS: Final[int] = 90_000
# A track the user never played is rejected once skipped this often, over this many distinct days: one session of
# skips through a playlist is not a verdict. Measured on a history of 237k listens: a few hundred tracks, and a sample
# checked by ear held no track the listener likes.
TRACK_REJECTION_MIN_SKIPS: Final[int] = 3
TRACK_REJECTION_MIN_DAYS: Final[int] = 2

# An artist to explore: few tracks in the library, but well rated
ARTIST_CANDIDATE_MAX_TRACKS: Final[int] = 5
ARTIST_CANDIDATE_MIN_AVG: Final[float] = 7.0
PLAYLIST_TITLE_MAX_LENGTH: Final[int] = 512
# The tracks an advisor playlist aims at: each one more is a pick to pay
DISCOVERY_PLAYLIST_LIMIT_MAX: Final[int] = 30
# A request sent to the advisor in every prompt of the run, paid by the token
DISCOVERY_PROMPT_MAX_LENGTH: Final[int] = 500
# The tracks of a history playlist, sent to the provider in one creation
HISTORY_PLAYLIST_LIMIT_MAX: Final[int] = 200
# The languages a history playlist filters on: a few, as a track is sung in three at most
HISTORY_PLAYLIST_LOCALES_MAX: Final[int] = 10

# A taste build cuts the listening history into periods, at most TASTE_PERIODS_MAX: each is an LLM call and a merge, so
# the bound on the cost whatever the library, and each holds about one era of the timeline. Measured on a library of
# about 10k played tracks: 50 periods forced merges that squeezed the oldest years into one era, 20 spread the timeline
# over the whole history. A small library gets fewer periods, of TASTE_PERIOD_TRACKS_MIN played tracks or more.
TASTE_PERIODS_MAX: Final[int] = 20
TASTE_PERIOD_TRACKS_MIN: Final[int] = 200
# The tracks a period seeds, its most played first: the bound on a segment prompt, about 33k tokens at this value.
# Measured on a library of about 10k played tracks: 2,000 seeds every one (the fullest period held 1,809), 1,000 left
# 2,300 out.
TASTE_PERIOD_TRACKS_MAX: Final[int] = 2000
# Past this many eras, the two oldest become one: a long library keeps a readable timeline
TASTE_TIMELINE_MAX_ERAS: Final[int] = 15
# The periods an era spans at most, so the timeline keeps a grain of time whatever the merge model judges. Measured on
# a library of about 10k played tracks: absorbing on similarity alone left 3 eras for 20 periods, the first spanning 7
# years; at 3 periods an era, 20 periods give 7 eras at least.
TASTE_ERA_MAX_PERIODS: Final[int] = 3
TASTE_PROFILE_TITLE_MAX_LENGTH: Final[int] = 255
# A profile name keys the profile in the API's URLs: a slug, never a `/` nor a space to encode
TASTE_PROFILE_NAME_MAX_LENGTH: Final[int] = 64
TASTE_PROFILE_NAME_PATTERN: Final[str] = rf"^[A-Za-z0-9_-]{{1,{TASTE_PROFILE_NAME_MAX_LENGTH}}}$"
# Models return weights with up to 16 decimals: noise that costs prompt tokens at each later step
TASTE_WEIGHT_DECIMALS: Final[int] = 3

GENRE_MACRO_TAGS: Final[tuple[GenreTag, ...]] = (
    GenreTag.HIP_HOP,
    GenreTag.ELECTRONIC,
    GenreTag.ROCK,
    GenreTag.POP,
    GenreTag.RNB,
    GenreTag.JAZZ,
    GenreTag.CLASSICAL,
    GenreTag.REGGAE,
    GenreTag.COUNTRY,
    GenreTag.LATIN,
    GenreTag.METAL,
    GenreTag.FOLK,
    GenreTag.WORLD,
)

GENRE_MESO_TAGS: Final[tuple[GenreTag, ...]] = (
    # hip-hop
    GenreTag.RAP,
    GenreTag.TRAP,
    GenreTag.DRILL,
    GenreTag.BOOM_BAP,
    GenreTag.LO_FI_HIP_HOP,
    # electronic
    GenreTag.HOUSE,
    GenreTag.TECHNO,
    GenreTag.DRUM_AND_BASS,
    GenreTag.AMBIENT_ELECTRONIC,
    GenreTag.TRANCE,
    GenreTag.DUBSTEP,
    # rock
    GenreTag.INDIE_ROCK,
    GenreTag.ALTERNATIVE_ROCK,
    GenreTag.PUNK,
    GenreTag.HARD_ROCK,
    GenreTag.GRUNGE,
    GenreTag.POST_ROCK,
    GenreTag.PROGRESSIVE_ROCK,
    GenreTag.PSYCHEDELIC_ROCK,
    # pop
    GenreTag.SYNTH_POP,
    GenreTag.ELECTRO_POP,
    GenreTag.DANCE_POP,
    GenreTag.INDIE_POP,
    GenreTag.K_POP,
    # r-n-b
    GenreTag.CONTEMPORARY_RNB,
    GenreTag.NEO_SOUL,
    GenreTag.FUNK,
    GenreTag.TRAP_SOUL,
    # jazz
    GenreTag.JAZZ_FUSION,
    GenreTag.SMOOTH_JAZZ,
    GenreTag.BEBOP,
    GenreTag.NU_JAZZ,
    # classical
    GenreTag.BAROQUE,
    GenreTag.ROMANTIC_ERA,
    GenreTag.CONTEMPORARY_CLASSICAL,
    # reggae
    GenreTag.ROOTS_REGGAE,
    GenreTag.DANCEHALL,
    GenreTag.DUB,
    # country
    GenreTag.OUTLAW_COUNTRY,
    GenreTag.FOLK_COUNTRY,
    GenreTag.BLUEGRASS,
    # latin
    GenreTag.REGGAETON,
    GenreTag.SALSA,
    GenreTag.CUMBIA,
    GenreTag.BOSSA_NOVA,
    GenreTag.LATIN_POP,
    GenreTag.FLAMENCO,
    # metal
    GenreTag.HEAVY_METAL,
    GenreTag.BLACK_METAL,
    GenreTag.DEATH_METAL,
    GenreTag.NU_METAL,
    GenreTag.THRASH_METAL,
    GenreTag.DOOM_METAL,
    # folk
    GenreTag.INDIE_FOLK,
    GenreTag.ACOUSTIC_FOLK,
    GenreTag.SINGER_SONGWRITER,
    # world
    GenreTag.AFROBEATS,
    GenreTag.ARABIC,
    GenreTag.BALKAN,
    GenreTag.CELTIC,
)

GENRE_MICRO_TAGS: Final[tuple[GenreTag, ...]] = (
    # rap
    GenreTag.AFRO_RAP,
    GenreTag.CLOUD_RAP,
    GenreTag.MELODIC_RAP,
    GenreTag.CONSCIOUS_RAP,
    GenreTag.GANGSTA_RAP,
    GenreTag.MUMBLE_RAP,
    # trap
    GenreTag.PHONK,
    GenreTag.PLUGG,
    GenreTag.RAGE_TRAP,
    GenreTag.SAD_TRAP,
    # drill
    GenreTag.UK_DRILL,
    GenreTag.NY_DRILL,
    GenreTag.CHICAGO_DRILL,
    # boom-bap
    GenreTag.EAST_COAST_RAP,
    GenreTag.GOLDEN_AGE,
    # lo-fi hip-hop
    GenreTag.LO_FI_BEATS,
    GenreTag.LO_FI_JAZZ_HOP,
    # house
    GenreTag.DEEP_HOUSE,
    GenreTag.TECH_HOUSE,
    GenreTag.AFRO_HOUSE,
    GenreTag.PROGRESSIVE_HOUSE,
    GenreTag.TROPICAL_HOUSE,
    GenreTag.FUTURE_HOUSE,
    # techno
    GenreTag.INDUSTRIAL_TECHNO,
    GenreTag.MINIMAL_TECHNO,
    GenreTag.MELODIC_TECHNO,
    GenreTag.HARD_TECHNO,
    # drum-and-bass
    GenreTag.LIQUID_DNB,
    GenreTag.NEUROFUNK,
    GenreTag.JUMP_UP,
    # ambient-electronic
    GenreTag.DARK_AMBIENT,
    GenreTag.CHILLWAVE,
    GenreTag.VAPORWAVE,
    # trance
    GenreTag.PSYTRANCE,
    GenreTag.PROGRESSIVE_TRANCE,
    GenreTag.UPLIFTING_TRANCE,
    # dubstep
    GenreTag.FUTURE_BASS,
    GenreTag.BROSTEP,
    # indie-rock
    GenreTag.SHOEGAZE,
    GenreTag.EMO,
    GenreTag.MATH_ROCK,
    # punk
    GenreTag.HARDCORE_PUNK,
    GenreTag.POST_PUNK,
    GenreTag.POP_PUNK,
    GenreTag.GARAGE_PUNK,
    # post-rock
    GenreTag.CINEMATIC_ROCK,
    # progressive-rock
    GenreTag.ART_ROCK,
    GenreTag.KRAUTROCK,
    # synth-pop
    GenreTag.DARKWAVE,
    GenreTag.NEW_WAVE,
    GenreTag.DREAM_POP,
    # electro-pop
    GenreTag.HYPERPOP,
    GenreTag.BEDROOM_POP,
    # dance-pop
    GenreTag.DISCO_POP,
    GenreTag.NU_DISCO,
    # indie-pop
    GenreTag.CHAMBER_POP,
    # k-pop
    GenreTag.KPOP_GROUP,
    GenreTag.KPOP_SOLO,
    # contemporary-r-n-b
    GenreTag.ALT_RNB,
    GenreTag.QUIET_STORM,
    # neo-soul
    GenreTag.SOUL_JAZZ,
    GenreTag.ACOUSTIC_SOUL,
    # funk
    GenreTag.G_FUNK,
    GenreTag.P_FUNK,
    # jazz
    GenreTag.ECM_JAZZ,
    GenreTag.HARD_BOP,
    GenreTag.COOL_JAZZ,
    GenreTag.JAZZ_HOP,
    GenreTag.SPIRITUAL_JAZZ,
    # classical
    GenreTag.MINIMALIST,
    GenreTag.NEO_CLASSICAL,
    # reggae
    GenreTag.LOVERS_ROCK,
    GenreTag.AFRO_DANCEHALL,
    # latin
    GenreTag.LATIN_TRAP,
    GenreTag.SALSA_ROMANTICA,
    GenreTag.TIMBA,
    GenreTag.POP_EN_ESPANOL,
    GenreTag.BALADA,
    GenreTag.FLAMENCO_NUEVO,
    # metal
    GenreTag.STONER_METAL,
    GenreTag.SLUDGE_METAL,
    GenreTag.ATMOSPHERIC_BLACK,
    GenreTag.SYMPHONIC_METAL,
    GenreTag.MELODIC_DEATH,
    GenreTag.FUNERAL_DOOM,
    GenreTag.RAP_METAL,
    # folk
    GenreTag.FREAK_FOLK,
    GenreTag.AMERICANA_FOLK,
    # world
    GenreTag.AFROPOP,
    GenreTag.AFRO_FUSION,
    GenreTag.KHALEEJI,
    GenreTag.NORTH_AFRICAN,
    GenreTag.LEVANT_POP,
)
