import uuid
from datetime import datetime

from sqlalchemy import DateTime
from sqlalchemy import Enum
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import String
from sqlalchemy import UniqueConstraint
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

from museflow.domain.const import PUSH_AUTH_LENGTH
from museflow.domain.const import PUSH_ENDPOINT_MAX_LENGTH
from museflow.domain.const import PUSH_P256DH_LENGTH
from museflow.domain.const import USER_IDENTITY_ISSUER_MAX_LENGTH
from museflow.domain.const import USER_IDENTITY_SUBJECT_MAX_LENGTH
from museflow.domain.entities.user import EmailToken
from museflow.domain.entities.user import User as UserEntity
from museflow.domain.entities.user import UserPushSubscription
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import Locale
from museflow.infrastructure.adapters.database.models.base import Base
from museflow.infrastructure.adapters.database.models.base import DatetimeTrackMixin
from museflow.infrastructure.adapters.database.models.base import UUIDIdMixin


class UserModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    __tablename__ = "museflow_user"

    # Lowercased by the inputs, which every write goes through. Accepted risk: no CHECK backs it, as the repository
    # turns an integrity error into an email already taken, and a broken check would answer a misleading 409
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str | None] = mapped_column(String(255), nullable=True)
    locale: Mapped[Locale] = mapped_column(
        Enum(Locale), nullable=False, default=Locale.EN, server_default=Locale.EN.name
    )
    # Bounded by `ClientSettingsPatch`, and their total by `update_user`
    client_settings: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, default_factory=dict, server_default=text("'{}'::jsonb")
    )

    is_active: Mapped[bool] = mapped_column(default=True)

    def to_entity(self) -> UserEntity:
        return UserEntity(
            id=self.id,
            email=self.email,
            hashed_password=self.hashed_password,
            locale=self.locale,
            client_settings=self.client_settings,
            is_active=self.is_active,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class UserIdentityModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    __tablename__ = "museflow_user_identity"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("museflow_user.id", ondelete="CASCADE"), nullable=False)
    issuer: Mapped[str] = mapped_column(String(USER_IDENTITY_ISSUER_MAX_LENGTH), nullable=False)
    subject: Mapped[str] = mapped_column(String(USER_IDENTITY_SUBJECT_MAX_LENGTH), nullable=False, repr=False)

    __table_args__ = (
        UniqueConstraint("issuer", "subject", name="uq_museflow_user_identity_issuer_subject"),
        # The user first: its index also serves the cascade of a deleted account
        UniqueConstraint("user_id", "issuer", name="uq_museflow_user_identity_user_id_issuer"),
    )


class UserSessionModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    __tablename__ = "museflow_user_session"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # The hash, never the token: a copy of the table renews no session
    refresh_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_refresh_token_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    def to_entity(self) -> UserSession:
        return UserSession(
            id=self.id,
            user_id=self.user_id,
            refresh_token_hash=self.refresh_token_hash,
            previous_refresh_token_hash=self.previous_refresh_token_hash,
            expires_at=self.expires_at,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class UserPushSubscriptionModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    __tablename__ = "museflow_user_push_subscription"

    # The session, which gives the user too: whatever ends it (a logout, a password change) stops its notifications
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("museflow_user_session.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )

    # Out of the repr: whoever holds them can address the device
    endpoint: Mapped[str] = mapped_column(String(PUSH_ENDPOINT_MAX_LENGTH), unique=True, nullable=False, repr=False)
    p256dh: Mapped[str] = mapped_column(String(PUSH_P256DH_LENGTH), nullable=False, repr=False)
    auth: Mapped[str] = mapped_column(String(PUSH_AUTH_LENGTH), nullable=False, repr=False)

    def to_entity(self) -> UserPushSubscription:
        return UserPushSubscription(
            id=self.id,
            session_id=self.session_id,
            endpoint=self.endpoint,
            p256dh=self.p256dh,
            auth=self.auth,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class EmailTokenModel(UUIDIdMixin, DatetimeTrackMixin, Base, kw_only=True):
    __tablename__ = "museflow_user_email_token"

    purpose: Mapped[EmailTokenPurpose] = mapped_column(Enum(EmailTokenPurpose), nullable=False)
    # The address the link was sent to: a registration's has no account yet, a reset's is found by it, and an email
    # change's is the new one
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    # Only an email change's link has one: a deleted account takes its links with it
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("museflow_user.id", ondelete="CASCADE"),
        default=None,
    )
    # Only a registration's link has one: the language of the account it creates
    locale: Mapped[Locale | None] = mapped_column(Enum(Locale), default=None)

    # The hash, never the secret: a copy of the table opens no link
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    # Indexed for the sweep, which deletes the expired ones of every address
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)

    # One live link per address and purpose, or per account and purpose for an email change: a new one replaces it.
    # Two accounts asking the same new address each get theirs, the first to open it takes the address
    __table_args__ = (
        Index(
            "uq_museflow_user_email_token_purpose_email",
            "purpose",
            "email",
            unique=True,
            postgresql_where=text("user_id IS NULL"),
        ),
        # The user first: the index also serves the cascade of a deleted account
        Index(
            "uq_museflow_user_email_token_user_id_purpose",
            "user_id",
            "purpose",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
        ),
    )

    def to_entity(self) -> EmailToken:
        return EmailToken(
            id=self.id,
            purpose=self.purpose,
            email=self.email,
            user_id=self.user_id,
            locale=self.locale,
            token_hash=self.token_hash,
            expires_at=self.expires_at,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )
