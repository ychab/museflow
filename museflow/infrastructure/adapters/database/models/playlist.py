import uuid

from sqlalchemy import Enum
from sqlalchemy import ForeignKey
from sqlalchemy import Integer
from sqlalchemy import String
from sqlalchemy import Text
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

from museflow.domain.const import PLAYLIST_TITLE_MAX_LENGTH
from museflow.domain.const import PROVIDER_ID_MAX_LENGTH
from museflow.domain.entities.playlist import Playlist as PlaylistEntity
from museflow.domain.entities.playlist import PlaylistVerdict
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import Verdict
from museflow.domain.enums import VerdictReason
from museflow.infrastructure.adapters.database.models.base import Base
from museflow.infrastructure.adapters.database.models.base import DatetimeTrackMixin
from museflow.infrastructure.adapters.database.models.base import UUIDIdMixin


class PlaylistModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    __tablename__ = "museflow_playlist"

    # Identity / FK
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        sort_order=-50,
    )

    # Provider
    provider: Mapped[MusicProvider] = mapped_column(Enum(MusicProvider), nullable=False, sort_order=-48)
    provider_id: Mapped[str] = mapped_column(String(PROVIDER_ID_MAX_LENGTH), nullable=False, sort_order=-47)
    snapshot_id: Mapped[str | None] = mapped_column(
        String(PROVIDER_ID_MAX_LENGTH), nullable=True, default=None, sort_order=-46
    )

    # Content
    type: Mapped[PlaylistType] = mapped_column(Enum(PlaylistType), nullable=False)
    title: Mapped[str] = mapped_column(String(PLAYLIST_TITLE_MAX_LENGTH), nullable=False)
    # A GenreTag, unbounded as the tracks' genres: a new tag needs no schema change
    dominant_genre: Mapped[str | None] = mapped_column(String, nullable=True, default=None)

    # Advisor playlists only (discovery, explore) — nullable
    # (profile_id is set to NULL when the taste profile is deleted: indexed, as Postgres indexes no foreign key)
    profile_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("museflow_taste_profile.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        default=None,
    )
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    focus: Mapped[DiscoveryFocus | None] = mapped_column(Enum(DiscoveryFocus), nullable=True, default=None)
    # Unique: one job creates one playlist, which a retry of the job looks up
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("museflow_job.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
        default=None,
    )

    @classmethod
    def from_entity(cls, entity: PlaylistEntity) -> PlaylistModel:
        playlist_db = cls(
            id=entity.id,
            user_id=entity.user_id,
            provider=entity.provider,
            provider_id=entity.provider_id,
            snapshot_id=entity.snapshot_id,
            type=entity.type,
            title=entity.title,
            dominant_genre=entity.dominant_genre.value if entity.dominant_genre else None,
            profile_id=entity.profile_id,
            reasoning=entity.reasoning,
            prompt=entity.prompt,
            focus=entity.focus,
            job_id=entity.job_id,
        )
        # Not an init field: set it so that the row keeps the date of the playlist.
        playlist_db.created_at = entity.created_at
        return playlist_db

    def to_entity(
        self,
        *,
        profile_name: str | None,
        verdict: Verdict | None,
        verdict_reason: VerdictReason | None,
        cover_provider_id: str | None,
    ) -> PlaylistEntity:
        return PlaylistEntity(
            id=self.id,
            user_id=self.user_id,
            provider=self.provider,
            provider_id=self.provider_id,
            snapshot_id=self.snapshot_id,
            type=self.type,
            title=self.title,
            dominant_genre=GenreTag(self.dominant_genre) if self.dominant_genre else None,
            profile_id=self.profile_id,
            profile_name=profile_name,
            reasoning=self.reasoning,
            prompt=self.prompt,
            focus=self.focus,
            job_id=self.job_id,
            verdict=verdict,
            verdict_reason=verdict_reason,
            cover_provider_id=cover_provider_id,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class PlaylistTrackModel(UUIDIdMixin, Base, kw_only=True):
    """Join table linking playlists to the user's tracks."""

    __tablename__ = "museflow_playlist_track"

    playlist_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_playlist.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        sort_order=-50,
    )
    # Indexed: Postgres indexes no foreign key, and each track deleted (a batch takes hundreds) looks up its rows here
    user_track_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user_track.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        sort_order=-49,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, sort_order=-48)


class PlaylistVerdictModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    """Outlives its playlist: the user most likely deletes the bad ones, whose verdicts must still count."""

    __tablename__ = "museflow_playlist_verdict"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        sort_order=-50,
    )
    # NULL once the playlist is deleted
    playlist_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("museflow_playlist.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
        sort_order=-49,
    )

    verdict: Mapped[Verdict] = mapped_column(Enum(Verdict), nullable=False)
    reason: Mapped[VerdictReason | None] = mapped_column(Enum(VerdictReason), nullable=True, default=None)

    # Copied from the playlist, gone with it. No foreign key on the run: it has no table of its own
    type: Mapped[PlaylistType] = mapped_column(Enum(PlaylistType), nullable=False)
    focus: Mapped[DiscoveryFocus | None] = mapped_column(Enum(DiscoveryFocus), nullable=True, default=None)
    run_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True, default=None)

    # The ratings of the playlist's tracks, set when it is deleted: NULL before, or when it had no track
    tracks_count: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    rated_count: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    rated_sum: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)

    @classmethod
    def from_entity(cls, entity: PlaylistVerdict) -> PlaylistVerdictModel:
        return cls(
            id=entity.id,
            user_id=entity.user_id,
            playlist_id=entity.playlist_id,
            verdict=entity.verdict,
            reason=entity.reason,
            type=entity.type,
            focus=entity.focus,
            run_id=entity.run_id,
        )
