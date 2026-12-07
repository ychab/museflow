from typing import Final

# A name a provider or a user gives (track, album, artist). At 4 bytes a character at most, it always fits in an index
# entry (~2.7 kB), past which PostgreSQL fails the whole save.
NAME_MAX_LENGTH: Final[int] = 512


def is_name_too_long(*names: str | None) -> bool:
    return any(name is not None and len(name) > NAME_MAX_LENGTH for name in names)
