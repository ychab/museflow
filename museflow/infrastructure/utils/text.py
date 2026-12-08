from typing import Final

# The name of a track, of its album or of one of its artists, from a provider or a user. At 4 bytes a character at
# most, it always fits in an index entry (~2.7 kB), past which PostgreSQL fails the whole save.
TRACK_NAME_MAX_LENGTH: Final[int] = 512


def is_track_name_too_long(*names: str | None) -> bool:
    return any(name is not None and len(name) > TRACK_NAME_MAX_LENGTH for name in names)
