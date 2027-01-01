import uuid
from datetime import UTC
from datetime import datetime
from typing import Any
from typing import Final

from pydantic import EmailStr

from sqlalchemy import Text
from sqlalchemy import cast
from sqlalchemy import delete
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.inputs.user import UserCreateInput
from museflow.application.inputs.user import UserPushSubscriptionSetInput
from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.repositories.users import EmailTokenRepository
from museflow.application.ports.repositories.users import UserIdentityRepository
from museflow.application.ports.repositories.users import UserPushSubscriptionRepository
from museflow.application.ports.repositories.users import UserRepository
from museflow.application.ports.repositories.users import UserSessionRepository
from museflow.domain.entities.user import EmailToken
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserPushSubscription
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import Locale
from museflow.domain.exceptions import UserAlreadyExistsError
from museflow.domain.exceptions import UserEmailAlreadyExistsError
from museflow.domain.exceptions import UserSessionNotFoundError
from museflow.infrastructure.adapters.database.models import EmailTokenModel
from museflow.infrastructure.adapters.database.models import UserIdentityModel
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.adapters.database.models import UserPushSubscriptionModel
from museflow.infrastructure.adapters.database.models import UserSessionModel


class UserSQLRepository(UserRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        stmt = select(UserModel).where(UserModel.id == user_id)
        result = await self.session.execute(stmt)
        user_db = result.scalar_one_or_none()

        return user_db.to_entity() if user_db else None

    async def get_by_email(self, email: EmailStr) -> User | None:
        stmt = select(UserModel).where(UserModel.email == str(email))
        result = await self.session.execute(stmt)
        user_db = result.scalar_one_or_none()

        return user_db.to_entity() if user_db else None

    async def create(self, user_in: UserCreateInput, hashed_password: str | None) -> User:
        user_dict: dict[str, Any] = user_in.model_dump(exclude={"password"})
        user_dict["hashed_password"] = hashed_password

        user_db = UserModel(**user_dict)

        # The email is the only unique column: the constraint settles a race the use case's check can't see. The
        # savepoint keeps the session usable after the conflict.
        try:
            async with self.session.begin_nested():
                self.session.add(user_db)
        except IntegrityError as e:
            raise UserAlreadyExistsError("Email already registered") from e

        await self.session.refresh(user_db)

        return user_db.to_entity()

    async def update(self, user_id: uuid.UUID, user_in: UserUpdateInput, hashed_password: str | None = None) -> User:
        update_data: dict[str, Any] = user_in.model_dump(exclude_unset=True, exclude={"password"})

        if hashed_password:
            update_data["hashed_password"] = hashed_password

        if user_in.client_settings is not None:
            settings = {key: value for key, value in user_in.client_settings.items() if value is not None}
            removed_keys = [key for key, value in user_in.client_settings.items() if value is None]
            # Merged by the database: two devices writing at once lose nothing. The removal first, as PostgreSQL binds
            # `-` tighter than `||`
            kept_settings = UserModel.client_settings.op("-", return_type=JSONB())(cast(removed_keys, ARRAY(Text)))
            update_data["client_settings"] = kept_settings.op("||")(cast(settings, JSONB))

        stmt = update(UserModel).where(UserModel.id == user_id).values(**update_data).returning(UserModel)
        try:
            async with self.session.begin_nested():
                result = await self.session.execute(stmt)
        except IntegrityError as e:
            raise UserEmailAlreadyExistsError() from e

        user_db = result.scalar_one()

        return user_db.to_entity()

    async def delete(self, user_id: uuid.UUID) -> None:
        stmt = delete(UserModel).where(UserModel.id == user_id)

        await self.session.execute(stmt)


class UserIdentitySQLRepository(UserIdentityRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_user(self, issuer: str, subject: str) -> User | None:
        stmt = (
            select(UserModel)
            .join(UserIdentityModel, UserIdentityModel.user_id == UserModel.id)
            .where(UserIdentityModel.issuer == issuer, UserIdentityModel.subject == subject)
        )
        result = await self.session.execute(stmt)
        user_db = result.scalar_one_or_none()

        return user_db.to_entity() if user_db else None

    async def upsert(self, user_id: uuid.UUID, issuer: str, subject: str) -> None:
        # One at a time per user: ON CONFLICT settles a race on one unique constraint, and the table has two. Two first
        # logins at once would break the other
        await self.session.execute(select(UserModel.id).where(UserModel.id == user_id).with_for_update(key_share=True))

        stmt = (
            pg_insert(UserIdentityModel)
            .values(id=uuid.uuid4(), user_id=user_id, issuer=issuer, subject=subject)
            .on_conflict_do_update(
                index_elements=["user_id", "issuer"],
                set_={"subject": subject, "updated_at": datetime.now(UTC)},
            )
        )
        await self.session.execute(stmt)

    async def purge(self, user_id: uuid.UUID) -> None:
        await self.session.execute(delete(UserIdentityModel).where(UserIdentityModel.user_id == user_id))


class UserSessionSQLRepository(UserSessionRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, user_id: uuid.UUID, refresh_token_hash: str, expires_at: datetime) -> UserSession:
        user_session_db = UserSessionModel(
            user_id=user_id,
            refresh_token_hash=refresh_token_hash,
            expires_at=expires_at,
        )

        self.session.add(user_session_db)
        await self.session.flush()

        return user_session_db.to_entity()

    async def get(self, session_id: uuid.UUID) -> UserSession | None:
        stmt = select(UserSessionModel).where(UserSessionModel.id == session_id)
        result = await self.session.execute(stmt)
        user_session_db = result.scalar_one_or_none()

        return user_session_db.to_entity() if user_session_db else None

    async def get_user(self, session_id: uuid.UUID, user_id: uuid.UUID) -> User | None:
        stmt = (
            select(UserModel)
            .join(UserSessionModel, UserSessionModel.user_id == UserModel.id)
            .where(
                UserSessionModel.id == session_id,
                UserSessionModel.user_id == user_id,
                UserSessionModel.expires_at > datetime.now(UTC),
            )
        )
        result = await self.session.execute(stmt)
        user_db = result.scalar_one_or_none()

        return user_db.to_entity() if user_db else None

    async def rotate(
        self,
        session_id: uuid.UUID,
        refresh_token_hash: str,
        new_refresh_token_hash: str,
        expires_at: datetime,
    ) -> UserSession | None:
        # The row lock of the UPDATE makes a concurrent one wait, then read the new hash: it updates no row
        stmt = (
            update(UserSessionModel)
            .where(
                UserSessionModel.id == session_id,
                UserSessionModel.refresh_token_hash == refresh_token_hash,
                UserSessionModel.expires_at > datetime.now(UTC),
            )
            .values(
                refresh_token_hash=new_refresh_token_hash,
                previous_refresh_token_hash=UserSessionModel.refresh_token_hash,
                expires_at=expires_at,
            )
            .returning(UserSessionModel)
        )
        result = await self.session.execute(stmt)
        user_session_db = result.scalar_one_or_none()

        return user_session_db.to_entity() if user_session_db else None

    async def delete(self, session_id: uuid.UUID) -> None:
        stmt = delete(UserSessionModel).where(UserSessionModel.id == session_id)

        await self.session.execute(stmt)

    async def purge(self, user_id: uuid.UUID, keep_session_id: uuid.UUID | None = None) -> None:
        stmt = delete(UserSessionModel).where(UserSessionModel.user_id == user_id)
        if keep_session_id is not None:
            stmt = stmt.where(UserSessionModel.id != keep_session_id)

        await self.session.execute(stmt)

    async def delete_expired(self, user_id: uuid.UUID) -> None:
        stmt = delete(UserSessionModel).where(
            UserSessionModel.user_id == user_id,
            UserSessionModel.expires_at <= datetime.now(UTC),
        )

        await self.session.execute(stmt)


class UserPushSubscriptionSQLRepository(UserPushSubscriptionRepository):
    # Any number, the same for every process: it names the lock, and no other advisory lock of the database takes it
    _UPSERT_LOCK_KEY: Final[int] = 623

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert(self, session_id: uuid.UUID, subscription_in: UserPushSubscriptionSetInput) -> None:
        # One at a time, until the commit: ON CONFLICT settles a race on one unique column, and the table has two. Two
        # sessions sending one endpoint at once would each find none to take, then the second would break its
        # constraint. One lock for all rather than one per endpoint: two sessions swapping theirs would deadlock.
        await self.session.execute(select(func.pg_advisory_xact_lock(self._UPSERT_LOCK_KEY)))

        # The session before any subscription, the order of the cascade that ends it: the other way round, a purge of
        # the user's sessions and this would each wait on the other. Locked, it can't end before the insert naming it
        session_stmt = (
            select(UserSessionModel.id)
            .where(UserSessionModel.id == session_id)
            .with_for_update(read=True, key_share=True)
        )
        if (await self.session.execute(session_stmt)).scalar_one_or_none() is None:
            raise UserSessionNotFoundError()

        await self.session.execute(
            delete(UserPushSubscriptionModel).where(
                UserPushSubscriptionModel.endpoint == subscription_in.endpoint,
                UserPushSubscriptionModel.session_id != session_id,
            )
        )

        values = {
            "endpoint": subscription_in.endpoint,
            "p256dh": subscription_in.p256dh,
            "auth": subscription_in.auth,
        }
        stmt = (
            pg_insert(UserPushSubscriptionModel)
            .values(id=uuid.uuid4(), session_id=session_id, **values)
            .on_conflict_do_update(index_elements=["session_id"], set_={**values, "updated_at": datetime.now(UTC)})
        )
        await self.session.execute(stmt)

    async def get_list(self, user_id: uuid.UUID, limit: int) -> list[UserPushSubscription]:
        stmt = (
            select(UserPushSubscriptionModel)
            .join(UserSessionModel, UserSessionModel.id == UserPushSubscriptionModel.session_id)
            .where(UserSessionModel.user_id == user_id, UserSessionModel.expires_at > datetime.now(UTC))
            .order_by(UserPushSubscriptionModel.updated_at.desc(), UserPushSubscriptionModel.id)
            .limit(limit)
        )

        result = await self.session.execute(stmt)
        return [row.to_entity() for row in result.scalars()]

    async def delete(self, session_id: uuid.UUID) -> None:
        stmt = delete(UserPushSubscriptionModel).where(UserPushSubscriptionModel.session_id == session_id)

        await self.session.execute(stmt)

    async def delete_by_endpoint(self, endpoint: str) -> None:
        stmt = delete(UserPushSubscriptionModel).where(UserPushSubscriptionModel.endpoint == endpoint)

        await self.session.execute(stmt)


class EmailTokenSQLRepository(EmailTokenRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert(
        self,
        purpose: EmailTokenPurpose,
        email: str,
        token_hash: str,
        expires_at: datetime,
        user_id: uuid.UUID | None = None,
        locale: Locale | None = None,
    ) -> None:
        # PostgreSQL infers a partial unique index only from its columns and its condition
        if user_id is None:
            index_elements = ["purpose", "email"]
            index_where = EmailTokenModel.user_id.is_(None)
        else:
            index_elements = ["user_id", "purpose"]
            index_where = EmailTokenModel.user_id.is_not(None)

        stmt = (
            pg_insert(EmailTokenModel)
            .values(
                id=uuid.uuid4(),
                purpose=purpose,
                email=email,
                user_id=user_id,
                locale=locale,
                token_hash=token_hash,
                expires_at=expires_at,
            )
            .on_conflict_do_update(
                index_elements=index_elements,
                index_where=index_where,
                set_={
                    "email": email,
                    "locale": locale,
                    "token_hash": token_hash,
                    "expires_at": expires_at,
                    "updated_at": datetime.now(UTC),
                },
            )
        )

        await self.session.execute(stmt)

    async def consume(self, purpose: EmailTokenPurpose, token_hash: str) -> EmailToken | None:
        stmt = (
            delete(EmailTokenModel)
            .where(EmailTokenModel.purpose == purpose, EmailTokenModel.token_hash == token_hash)
            .returning(EmailTokenModel)
        )
        result = await self.session.execute(stmt)
        email_token_db = result.scalar_one_or_none()

        return email_token_db.to_entity() if email_token_db else None

    async def delete(self, purpose: EmailTokenPurpose, email: str) -> None:
        stmt = delete(EmailTokenModel).where(
            EmailTokenModel.purpose == purpose,
            EmailTokenModel.email == email,
            # The links found by their address have no user, and the partial unique index covers them only
            EmailTokenModel.user_id.is_(None),
        )
        await self.session.execute(stmt)

    async def purge(self, user_id: uuid.UUID) -> None:
        stmt = delete(EmailTokenModel).where(EmailTokenModel.user_id == user_id)
        await self.session.execute(stmt)

    async def purge_expired(self) -> int:
        stmt = delete(EmailTokenModel).where(EmailTokenModel.expires_at <= datetime.now(UTC))
        result = await self.session.execute(stmt)

        return int(result.rowcount)  # type: ignore[attr-defined]
