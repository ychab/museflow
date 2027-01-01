import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Boolean
from sqlalchemy import DateTime
from sqlalchemy import Enum
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import Integer
from sqlalchemy import String
from sqlalchemy import UniqueConstraint
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

from museflow.domain.const import TASTE_PROFILE_TITLE_MAX_LENGTH
from museflow.domain.entities.taste import TasteProfile as TasteProfileEntity
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.value_objects.taste import TasteProfileData
from museflow.infrastructure.adapters.database.models.base import Base
from museflow.infrastructure.adapters.database.models.base import DatetimeTrackMixin
from museflow.infrastructure.adapters.database.models.base import UUIDIdMixin


class TasteProfileModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    __tablename__ = "museflow_taste_profile"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_museflow_taste_profile_user_name"),
        # One default per user at most; the repository keeps it at one as long as the user has a profile
        Index("uq_museflow_taste_profile_user_default", "user_id", unique=True, postgresql_where=text("is_default")),
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(TASTE_PROFILE_TITLE_MAX_LENGTH), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    profile: Mapped[TasteProfileData] = mapped_column(JSONB, nullable=False)

    profiler_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    tracks_count: Mapped[int] = mapped_column(Integer, nullable=False)
    logic_version: Mapped[str] = mapped_column(String(32), nullable=False)
    rated_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa.false())

    status: Mapped[TasteProfileStatus] = mapped_column(
        Enum(TasteProfileStatus), nullable=False, server_default=TasteProfileStatus.FINISHED.name
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa.false())
    checkpoint_profile: Mapped[TasteProfileData | None] = mapped_column(JSONB, nullable=True, default=None)
    checkpoint_batch_index: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    # Megabytes while building: loaded only by the build that resumes, never with the profile. None is SQL NULL, not a
    # JSON null: a checkpoint without periods keeps those saved.
    checkpoint_periods: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True, default=None, deferred=True
    )

    def to_entity(self) -> TasteProfileEntity:
        return TasteProfileEntity(
            id=self.id,
            name=self.name,
            title=self.title,
            user_id=self.user_id,
            profile=self.profile,
            profiler_metadata=self.profiler_metadata,
            tracks_count=self.tracks_count,
            logic_version=self.logic_version,
            rated_only=self.rated_only,
            status=self.status,
            is_default=self.is_default,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class TasteProfileBuildModel(UUIDIdMixin, Base, kw_only=True):
    """The lease of the build running on a profile, one per user and profile name.

    Apart from the profile: a build holds the name before its first checkpoint creates the profile row. A build killed
    without releasing its lease leaves an expired row, which the next build of the name takes over.
    """

    __tablename__ = "museflow_taste_profile_build"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_museflow_taste_profile_build_user_name"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("museflow_user.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # The fencing token: each build draws its own, and writes only while the lease still holds it.
    build_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # The job running the build, None for the CLI: the next try of the job takes its lease back at once. Indexed, as
    # Postgres indexes no foreign key: the sweep deleting old jobs looks up their builds here
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("museflow_job.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        default=None,
    )
