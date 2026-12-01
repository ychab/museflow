import uuid
from dataclasses import dataclass


@dataclass(frozen=True, kw_only=True)
class StoredPrefix:
    """A folder of a user's files, one level under a prefix (`history/<job_id>`), listed for a cleanup."""

    user_id: uuid.UUID
    prefix: str
