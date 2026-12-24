from typing import Any
from typing import Final

# Part of the API contract, published in the OpenAPI schema (the paths, the limits): clients rely on it, so it is
# a constant, never a setting that could vary between deployments.
API_V1_PREFIX: Final[str] = "/api/v1"

PAGE_LIMIT_DEFAULT: Final[int] = 20
PAGE_LIMIT_MAX: Final[int] = 100

# A ranking is computed whole, then cut: a client wanting more than a screen asks for this many once, and pages itself
STATS_LIMIT_DEFAULT: Final[int] = 20
STATS_LIMIT_MAX: Final[int] = 200
# A bound, not a tuning: long before it, every group's smoothed quality is the library's average
STATS_CONFIDENCE_MAX: Final[int] = 100

# The streaming history archive as uploaded, capped by the proxy, whose configuration a test keeps in step. An export
# of a large history weighs a fraction of it
HISTORY_ARCHIVE_MAX_SIZE_MB: Final[int] = 100

# Bounds the body of a batch delete: a client deleting more sends several requests
TRACK_BATCH_DELETE_MAX: Final[int] = 500

# Bounds the album covers asked at once: a page of tracks, or of playlists, one cover each
TRACK_COVERS_MAX: Final[int] = 100
# An ID at a provider (22 characters at Spotify): the most cover IDs asked at once still fit the URL length servers
# accept (8 KB for nginx)
PROVIDER_TRACK_ID_MAX_LENGTH: Final[int] = 64

# OAuth sets no length to a code: far above the few hundred characters a provider sends
OAUTH_CODE_MAX_LENGTH: Final[int] = 2_048
# Longer than any state the API sends
OAUTH_STATE_MAX_LENGTH: Final[int] = 128

# The ID of a request, the client's own or the API's, sent back on every answer: a user reports it with an error
REQUEST_ID_HEADER: Final[str] = "X-Request-ID"

# The OpenAPI header of every route answering a job
JOB_RETRY_AFTER_HEADER: Final[dict[str, Any]] = {
    "description": "Seconds to wait before polling the job again; absent once it has ended",
    "schema": {"type": "integer"},
}

# The OpenAPI answer of a route that queues a job
JOB_QUEUED_RESPONSE: Final[dict[str, Any]] = {
    "description": "The job is queued",
    "headers": {
        "Location": {"description": "The path of the job, to poll", "schema": {"type": "string"}},
        "Retry-After": JOB_RETRY_AFTER_HEADER,
    },
}
