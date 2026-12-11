import uuid
from datetime import datetime
from typing import TypedDict

from sqlalchemy import Boolean
from sqlalchemy import DateTime
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import Integer
from sqlalchemy import String
from sqlalchemy import UniqueConstraint
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

from museflow.domain.const import TRACK_FINGERPRINT_MAX_LENGTH
from museflow.domain.const import TRACK_NAME_MAX_LENGTH
from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import Track as TrackEntity
from museflow.domain.entities.track import UserTrack as UserTrackEntity
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.domain.value_objects.track import TrackPlay as TrackPlayEntity
from museflow.domain.value_objects.track import TrackSkip as TrackSkipEntity
from museflow.infrastructure.adapters.database.models.base import Base
from museflow.infrastructure.adapters.database.models.base import DatetimeTrackMixin
from museflow.infrastructure.adapters.database.models.base import NumericIdMixin
from museflow.infrastructure.adapters.database.models.base import UUIDIdMixin


class ProviderLinkDict(TypedDict):
    provider: str  # MusicProvider str value
    provider_id: str


class TrackModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    """A song of the catalog, shared by all its listeners: nothing here belongs to a user."""

    __tablename__ = "museflow_track"

    __table_args__ = (UniqueConstraint("fingerprint", name="uq_museflow_track_fingerprint"),)

    name: Mapped[str] = mapped_column(String(TRACK_NAME_MAX_LENGTH), nullable=False)

    provider_links: Mapped[list[ProviderLinkDict]] = mapped_column(JSONB, nullable=False, default_factory=list)

    artists: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default_factory=list)
    album_name: Mapped[str | None] = mapped_column(String(TRACK_NAME_MAX_LENGTH), nullable=True, default=None)

    fingerprint: Mapped[str] = mapped_column(String(TRACK_FINGERPRINT_MAX_LENGTH), nullable=False)

    genres: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default_factory=list)
    moods: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default_factory=list)
    locales: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True, default=None)
    # Until when no enrichment picks the track: a run claims it for its batch, and one left without an answer waits
    # as long before its next try. NULL: free.
    enrich_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    @classmethod
    def from_entity(cls, entity: TrackEntity) -> TrackModel:
        return cls(
            id=entity.id,
            name=entity.name,
            provider_links=[
                ProviderLinkDict(provider=link.provider.value, provider_id=link.provider_id)
                for link in entity.provider_links
            ],
            artists=entity.artists,
            album_name=entity.album_name,
            fingerprint=entity.fingerprint,
            genres=[genre.value for genre in entity.genres],
            moods=[mood.value for mood in entity.moods],
            locales=entity.locales,
        )

    def to_entity(self) -> TrackEntity:
        return TrackEntity(
            id=self.id,
            name=self.name,
            provider_links=[
                ProviderLink(provider=MusicProvider(link["provider"]), provider_id=link["provider_id"])
                for link in self.provider_links
            ],
            artists=self.artists,
            album_name=self.album_name,
            fingerprint=self.fingerprint,
            genres=[GenreTag(g) for g in self.genres],
            moods=[MoodTag(m) for m in self.moods],
            locales=self.locales,
        )


class UserTrackModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    """A track in a user's library: everything personal (plays, playlists) hangs on this row, not on the track."""

    __tablename__ = "museflow_user_track"

    __table_args__ = (
        # It starts with user_id: it also serves the reads by user and a user delete's cascade, no index of its own
        UniqueConstraint("user_id", "track_id", name="uq_museflow_user_track_user_track"),
        # In the order of a listener's ranking for the enrichment, ties included: each one reads its top tracks
        # without sorting the library
        Index(
            "ix_museflow_user_track_user_id_played_count",
            "user_id",
            text("played_count DESC"),
            "track_id",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user.id", ondelete="CASCADE"),
        nullable=False,
        sort_order=-50,
    )
    # RESTRICT: the catalog never takes a listener's ratings and plays away with a track
    track_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_track.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        sort_order=-49,
    )

    source: Mapped[int] = mapped_column(Integer, nullable=False, default=int(TrackSource.HISTORY))
    score: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    rating_skipped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    # The number of plays, kept so that the enrichment ranks the libraries without reading the plays: only the
    # insert of new plays grows it
    played_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    @classmethod
    def from_entity(cls, entity: UserTrackEntity) -> UserTrackModel:
        return cls(
            id=entity.id,
            user_id=entity.user_id,
            track_id=entity.track.id,
            source=int(entity.source),
            score=entity.score,
            rating_skipped=entity.rating_skipped,
        )

    def to_entity(
        self,
        track: TrackModel,
        *,
        played_count: int,
        played_at_first: datetime | None,
        played_at_last: datetime | None,
    ) -> UserTrackEntity:
        """The track and the play data are not on this row: the query that loads it joins them."""
        return UserTrackEntity(
            id=self.id,
            user_id=self.user_id,
            track=track.to_entity(),
            source=TrackSource(self.source),
            score=self.score,
            rating_skipped=self.rating_skipped,
            played_at_first=played_at_first,
            played_at_last=played_at_last,
            played_count=played_count,
        )


class TrackPlayModel(NumericIdMixin, Base, kw_only=True):
    """One listen of a track by a user: the only source of the play data."""

    __tablename__ = "museflow_track_play"

    # Also the index of the per-track aggregates: count, first and last play.
    __table_args__ = (
        UniqueConstraint("user_track_id", "played_at", name="uq_museflow_track_play_user_track_played_at"),
    )

    user_track_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user_track.id", ondelete="CASCADE"),
        nullable=False,
        sort_order=-50,
    )
    played_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @classmethod
    def from_entity(cls, entity: TrackPlayEntity) -> TrackPlayModel:
        return cls(user_track_id=entity.user_track_id, played_at=entity.played_at)


class TrackSkipModel(NumericIdMixin, Base, kw_only=True):
    """A listen the user cut short: kept apart from the plays, its track stays out of the user's library."""

    __tablename__ = "museflow_track_skip"

    # Also the index of the per-track aggregates of a user: count and distinct days.
    __table_args__ = (
        UniqueConstraint("user_id", "track_id", "skipped_at", name="uq_museflow_track_skip_user_track_skipped_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user.id", ondelete="CASCADE"),
        nullable=False,
        sort_order=-50,
    )
    # RESTRICT, as for the library: the catalog never takes a listener's skips away with a track
    track_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_track.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        sort_order=-49,
    )
    skipped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @classmethod
    def from_entity(cls, entity: TrackSkipEntity) -> TrackSkipModel:
        return cls(user_id=entity.user_id, track_id=entity.track_id, skipped_at=entity.skipped_at)
