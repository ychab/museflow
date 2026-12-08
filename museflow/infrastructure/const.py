from typing import Final

# The name of a track, of its album or of one of its artists. It comes from outside (a provider, an archive, a user):
# never trusted, it is bounded so that no input fills the storage or slows it down. At 4 bytes a character at most, it
# stays under an index entry (~2.7 kB), past which PostgreSQL fails the whole save.
TRACK_NAME_MAX_LENGTH: Final[int] = 512

# Two normalized texts and a separator, in ASCII: one byte a character, so it fits in the unique key's entry (~2.7 kB)
FINGERPRINT_MAX_LENGTH: Final[int] = 2_048
