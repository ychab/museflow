import uuid
from dataclasses import dataclass


@dataclass(frozen=True, kw_only=True)
class Page[T]:
    """One page of a collection: its items, and how many the whole collection holds.

    `limit` is None when the page holds the whole collection from `offset` on (the CLI lists everything).
    """

    items: list[T]
    total: int
    limit: int | None
    offset: int


@dataclass(frozen=True, kw_only=True)
class CursorPage[T, K]:
    """One page of a collection paged by key (keyset): its items, and the key the next page starts after.

    No total: counting the whole collection would read every row the key lets a page skip.
    """

    items: list[T]
    next_key: K | None = None


@dataclass(frozen=True, kw_only=True)
class TrackPageKey:
    """Where a page of tracks, sorted by name then ID, ends: the next one starts after it."""

    name: str
    id: uuid.UUID
