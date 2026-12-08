import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime

from museflow.domain.utils.text import generate_fingerprint
from museflow.domain.utils.text import normalize_text


@dataclass(frozen=True, kw_only=True)
class BlacklistedArtist:
    id: uuid.UUID
    user_id: uuid.UUID

    artist_name: str
    fingerprint: str = ""

    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        # Blank, it would be saved under an empty fingerprint, matching nothing
        if not self.artist_name.strip():
            raise ValueError("artist_name must not be blank")
        if not self.fingerprint:
            object.__setattr__(self, "fingerprint", normalize_text(self.artist_name))


@dataclass(frozen=True, kw_only=True)
class BlacklistedTrack:
    id: uuid.UUID
    user_id: uuid.UUID

    name: str
    artist_name: str
    fingerprint: str = ""

    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        # Blank, a name would be saved under an empty fingerprint part, matching nothing
        if not self.name.strip():
            raise ValueError("name must not be blank")
        if not self.artist_name.strip():
            raise ValueError("artist_name must not be blank")
        if not self.fingerprint:
            object.__setattr__(self, "fingerprint", generate_fingerprint(self.name, [self.artist_name]))
