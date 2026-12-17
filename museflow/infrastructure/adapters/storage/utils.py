from pathlib import PurePosixPath


def to_relative_path(key: str, allow_empty: bool = False) -> PurePosixPath:
    """The path of a key or of a prefix, relative to its user's files.

    Raises:
        ValueError: If the key is empty (unless allowed), absolute, or climbs out with `..`.
    """
    path = PurePosixPath(key)
    if path.is_absolute() or ".." in path.parts or (not path.parts and not allow_empty):
        raise ValueError(f"Invalid storage key: {key!r}")

    return path
