import uuid
from datetime import datetime
from typing import Final
from typing import TypedDict

from sqlalchemy import Boolean
from sqlalchemy import DateTime
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import Integer
from sqlalchemy import String
from sqlalchemy import UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import Track as TrackEntity
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.domain.value_objects.track import TrackPlay as TrackPlayEntity
from museflow.infrastructure.adapters.database.models.base import Base
from museflow.infrastructure.adapters.database.models.base import DatetimeTrackMixin
from museflow.infrastructure.adapters.database.models.base import NumericIdMixin
from museflow.infrastructure.adapters.database.models.base import UUIDIdMixin
from museflow.infrastructure.utils.text import TRACK_NAME_MAX_LENGTH

# Two normalized texts and a separator, in ASCII: one byte a character, so it fits in the unique key's entry (~2.7 kB)
FINGERPRINT_MAX_LENGTH: Final[int] = 2_048


class ProviderLinkDict(TypedDict):
    provider: str  # MusicProvider str value
    provider_id: str


class TrackPlayModel(NumericIdMixin, Base, kw_only=True):
    """One listen of a track: the only source of a track's play data."""

    __tablename__ = "museflow_track_play"

    # Also the index of the per-track aggregates: count, first and last play.
    __table_args__ = (UniqueConstraint("track_id", "played_at", name="uq_museflow_track_play_track_played_at"),)

    track_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_track.id", ondelete="CASCADE"),
        nullable=False,
        sort_order=-50,
    )
    played_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @classmethod
    def from_entity(cls, entity: TrackPlayEntity) -> TrackPlayModel:
        return cls(track_id=entity.track_id, played_at=entity.played_at)

    def to_entity(self) -> TrackPlayEntity:
        return TrackPlayEntity(track_id=self.track_id, played_at=self.played_at)


class TrackModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    __tablename__ = "museflow_track"

    __table_args__ = (
        UniqueConstraint("user_id", "fingerprint", name="uq_museflow_track_user_fingerprint"),
        # The search's sort: a page starts at its key in the index, instead of sorting all of the user's tracks
        # It starts with user_id: it also serves the reads by user and a user delete's cascade, no index of its own
        Index("ix_museflow_track_user_id_name_id", "user_id", "name", "id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user.id", ondelete="CASCADE"),
        nullable=False,
        sort_order=-50,
    )

    name: Mapped[str] = mapped_column(String(TRACK_NAME_MAX_LENGTH), nullable=False)

    provider_links: Mapped[list[ProviderLinkDict]] = mapped_column(JSONB, nullable=False, default_factory=list)

    artists: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default_factory=list)
    album_name: Mapped[str | None] = mapped_column(String(TRACK_NAME_MAX_LENGTH), nullable=True, default=None)

    # No index of its own: every lookup is by user, served by the unique constraint (user_id, fingerprint)
    fingerprint: Mapped[str] = mapped_column(String(FINGERPRINT_MAX_LENGTH), nullable=False)

    source: Mapped[int] = mapped_column(Integer, nullable=False, default=int(TrackSource.HISTORY))
    score: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    score_skipped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    genres: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default_factory=list)
    moods: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default_factory=list)
    locales: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True, default=None)

    @classmethod
    def from_entity(cls, entity: TrackEntity) -> TrackModel:
        return cls(
            id=entity.id,
            user_id=entity.user_id,
            name=entity.name,
            provider_links=[
                {"provider": link.provider.value, "provider_id": link.provider_id} for link in entity.provider_links
            ],
            artists=entity.artists,
            album_name=entity.album_name,
            fingerprint=entity.fingerprint,
            source=int(entity.source),
            score=entity.score,
            score_skipped=entity.score_skipped,
            genres=[g.value for g in entity.genres],
            moods=[m.value for m in entity.moods],
            locales=entity.locales,
        )

    def to_entity(
        self,
        *,
        played_count: int,
        played_at_first: datetime | None,
        played_at_last: datetime | None,
    ) -> TrackEntity:
        """The play data is not on the track: the query that loads it computes it from the plays."""
        return TrackEntity(
            id=self.id,
            user_id=self.user_id,
            name=self.name,
            provider_links=[
                ProviderLink(provider=MusicProvider(link["provider"]), provider_id=link["provider_id"])
                for link in self.provider_links
            ],
            artists=self.artists,
            album_name=self.album_name,
            fingerprint=self.fingerprint,
            played_at_first=played_at_first,
            played_at_last=played_at_last,
            played_count=played_count,
            source=TrackSource(self.source),
            score=self.score,
            score_skipped=self.score_skipped,
            genres=[GenreTag(g) for g in self.genres],
            moods=[MoodTag(m) for m in self.moods],
            locales=self.locales,
        )
