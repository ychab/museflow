import asyncio
import uuid
from datetime import UTC
from datetime import datetime
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

import pytest

from museflow.application.inputs.user import UserCreateInput
from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.repositories.users import UserIdentityRepository
from museflow.application.ports.repositories.users import UserPushSubscriptionRepository
from museflow.application.ports.repositories.users import UserRepository
from museflow.application.ports.repositories.users import UserSessionRepository
from museflow.application.ports.security import PasswordHasherPort
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.domain.exceptions import UserAlreadyExistsError
from museflow.domain.exceptions import UserEmailAlreadyExistsError
from museflow.domain.exceptions import UserSessionNotFoundError
from museflow.infrastructure.adapters.database.models import UserIdentityModel
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.adapters.database.models import UserPushSubscriptionModel
from museflow.infrastructure.adapters.database.models import UserSessionModel
from museflow.infrastructure.adapters.database.repositories.users import UserIdentitySQLRepository
from museflow.infrastructure.adapters.database.repositories.users import UserPushSubscriptionSQLRepository
from museflow.infrastructure.adapters.database.repositories.users import UserSessionSQLRepository

from tests.integration.factories.models.user import UserIdentityModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.integration.factories.models.user import UserPushSubscriptionModelFactory
from tests.integration.factories.models.user import UserSessionModelFactory
from tests.unit.factories.inputs.user import UserPushSubscriptionSetInputFactory


class TestUserSQLRepository:
    async def test__get_by_id__nominal(self, user: User, user_repository: UserRepository) -> None:
        user_db = await user_repository.get_by_id(user.id)
        assert user_db is not None

    async def test__get_by_id__none(self, user_repository: UserRepository) -> None:
        assert await user_repository.get_by_id(uuid.uuid4()) is None

    async def test__get_by_email__nominal(self, user: User, user_repository: UserRepository) -> None:
        user_db = await user_repository.get_by_email(user.email)
        assert user_db is not None

    async def test__get_by_email__none(self, user_repository: UserRepository) -> None:
        assert await user_repository.get_by_email("foo@example.com") is None

    async def test__create__nominal(
        self,
        user_create_in: UserCreateInput,
        user_repository: UserRepository,
        password_hasher: PasswordHasherPort,
    ) -> None:
        assert user_create_in.password is not None
        hashed_password = await password_hasher.hash(user_create_in.password)

        user = await user_repository.create(user_create_in, hashed_password=hashed_password)

        assert user.id
        assert user.email == user_create_in.email
        assert user.hashed_password is not None
        assert await password_hasher.verify(user_create_in.password, user.hashed_password)
        assert user.is_active is True
        assert user.created_at.tzinfo == UTC
        assert user.updated_at.tzinfo == UTC

    async def test__create__email_already_exists(
        self,
        user: User,
        user_create_in: UserCreateInput,
        user_repository: UserRepository,
    ) -> None:
        user_create_in = user_create_in.model_copy(update={"email": user.email})

        with pytest.raises(UserAlreadyExistsError):
            await user_repository.create(user_create_in, hashed_password="hashed")

    async def test__update__all(
        self,
        user: User,
        user_update_in: UserUpdateInput,
        user_repository: UserRepository,
        password_hasher: PasswordHasherPort,
    ) -> None:
        assert user_update_in.email is not None and user_update_in.password is not None
        hashed_password = await password_hasher.hash(user_update_in.password)

        assert user_update_in.email != user.email
        assert hashed_password != user.hashed_password

        user_updated = await user_repository.update(user.id, user_update_in, hashed_password)

        assert user_updated.email == user_update_in.email
        assert user_update_in.password is not None
        assert user_updated.hashed_password is not None
        assert await password_hasher.verify(user_update_in.password, user_updated.hashed_password)
        assert user_updated.is_active is True
        assert user_updated.created_at == user.created_at
        assert user_updated.updated_at >= user.updated_at

    async def test__update__no_password(
        self,
        user: User,
        user_update_in: UserUpdateInput,
        user_repository: UserRepository,
        password_hasher: PasswordHasherPort,
    ) -> None:
        assert user_update_in.email is not None and user_update_in.email != user.email

        # Trick to unset the password field automatically generated by Polyfactory.
        user_update_in.password = None
        user_update_in.model_fields_set.discard("password")

        user_updated = await user_repository.update(user.id, user_update_in)
        assert user_updated.email == user_update_in.email
        assert user_updated.hashed_password is not None
        assert await password_hasher.verify("testtest", user_updated.hashed_password)
        assert user_updated.updated_at >= user.updated_at

    async def test__update__email_already_exists(self, user: User, user_repository: UserRepository) -> None:
        other_db = await UserModelFactory.create_async()

        with pytest.raises(UserEmailAlreadyExistsError):
            await user_repository.update(user.id, UserUpdateInput(email=other_db.email))

    async def test__delete__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        user_repository: UserRepository,
    ) -> None:
        await user_repository.delete(user.id)

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        assert result.scalar_one_or_none() is None


class TestUserIdentitySQLRepository:
    async def test__get_user__other_issuer(self, user: User, user_identity_repository: UserIdentityRepository) -> None:
        await user_identity_repository.upsert(user.id, issuer="https://accounts.google.com", subject="1234567890")

        assert await user_identity_repository.get_user("https://accounts.google.com", "1234567890") == user
        assert await user_identity_repository.get_user("https://accounts.example.com", "1234567890") is None

    async def test__upsert__replace(self, user: User, user_identity_repository: UserIdentityRepository) -> None:
        await user_identity_repository.upsert(user.id, issuer="https://accounts.google.com", subject="1234567890")

        await user_identity_repository.upsert(user.id, issuer="https://accounts.google.com", subject="9876543210")

        assert await user_identity_repository.get_user("https://accounts.google.com", "1234567890") is None
        assert await user_identity_repository.get_user("https://accounts.google.com", "9876543210") == user

    async def test__upsert__concurrent__waits_for_the_user(
        self,
        async_session_trans: AsyncSession,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        user_id = (await UserModelFactory.create_async()).id
        await async_session_trans.commit()

        async def upsert() -> None:
            async with async_session_factory() as session, session.begin():
                await UserIdentitySQLRepository(session).upsert(
                    user_id, issuer="https://accounts.google.com", subject="1"
                )

        # The lock another login takes: the foreign key alone would not wait for it
        async with async_session_factory() as session, session.begin():
            await session.execute(select(UserModel.id).where(UserModel.id == user_id).with_for_update(key_share=True))
            upsert_task = asyncio.create_task(upsert())
            await asyncio.wait({upsert_task}, timeout=0.5)
            assert not upsert_task.done()

        await upsert_task

        stmt = select(UserIdentityModel.user_id)
        assert (await async_session_trans.execute(stmt)).scalar_one() == user_id

    async def test__purge(self, user: User, user_identity_repository: UserIdentityRepository) -> None:
        await UserIdentityModelFactory.create_async(user_id=user.id, subject="1234567890")
        other_user_db = await UserModelFactory.create_async()
        await UserIdentityModelFactory.create_async(user_id=other_user_db.id, subject="9876543210")

        await user_identity_repository.purge(user.id)

        assert await user_identity_repository.get_user("https://accounts.google.com", "1234567890") is None
        assert await user_identity_repository.get_user("https://accounts.google.com", "9876543210") is not None


class TestUserSessionSQLRepository:
    async def test__get_user__nominal(
        self,
        user: User,
        user_session: UserSession,
        user_session_repository: UserSessionRepository,
    ) -> None:
        session_user = await user_session_repository.get_user(user_session.id, user_id=user.id)
        assert session_user == user

    @pytest.mark.parametrize("user_session", [{"expires_at": datetime.now(UTC) - timedelta(seconds=1)}], indirect=True)
    async def test__get_user__expired(
        self,
        user: User,
        user_session: UserSession,
        user_session_repository: UserSessionRepository,
    ) -> None:
        assert await user_session_repository.get_user(user_session.id, user_id=user.id) is None

    async def test__get_user__other_user(
        self,
        user_session: UserSession,
        user_session_repository: UserSessionRepository,
    ) -> None:
        other_user_db = await UserModelFactory.create_async()

        assert await user_session_repository.get_user(user_session.id, user_id=other_user_db.id) is None

    async def test__rotate__nominal(
        self,
        user_session: UserSession,
        user_session_repository: UserSessionRepository,
    ) -> None:
        expires_at = datetime.now(UTC) + timedelta(days=30)

        rotated = await user_session_repository.rotate(
            session_id=user_session.id,
            refresh_token_hash=user_session.refresh_token_hash,
            new_refresh_token_hash="b" * 64,
            expires_at=expires_at,
        )

        assert rotated is not None
        assert rotated.id == user_session.id
        assert rotated.refresh_token_hash == "b" * 64
        assert rotated.previous_refresh_token_hash == user_session.refresh_token_hash
        assert rotated.expires_at == expires_at

    async def test__rotate__other_hash(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        user_session_repository: UserSessionRepository,
    ) -> None:
        rotated = await user_session_repository.rotate(
            session_id=user_session.id,
            refresh_token_hash="a" * 64,
            new_refresh_token_hash="b" * 64,
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )

        assert rotated is None
        user_session_db = await async_session_db.get(UserSessionModel, user_session.id)
        assert user_session_db is not None
        assert user_session_db.refresh_token_hash == user_session.refresh_token_hash

    @pytest.mark.parametrize("user_session", [{"expires_at": datetime.now(UTC) - timedelta(seconds=1)}], indirect=True)
    async def test__rotate__expired(
        self,
        user_session: UserSession,
        user_session_repository: UserSessionRepository,
    ) -> None:
        rotated = await user_session_repository.rotate(
            session_id=user_session.id,
            refresh_token_hash=user_session.refresh_token_hash,
            new_refresh_token_hash="b" * 64,
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )

        assert rotated is None

    async def test__purge__keep_session(
        self,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        user_session_repository: UserSessionRepository,
    ) -> None:
        other_session_db = await UserSessionModelFactory.create_async(user_id=user.id)
        other_user_session_db = await UserSessionModelFactory.create_async()

        await user_session_repository.purge(user.id, keep_session_id=user_session.id)

        stmt = select(UserSessionModel.id)
        session_ids = set((await async_session_db.execute(stmt)).scalars().all())
        assert other_session_db.id not in session_ids
        assert session_ids == {user_session.id, other_user_session_db.id}

    async def test__purge__all(
        self,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        user_session_repository: UserSessionRepository,
    ) -> None:
        other_user_session_db = await UserSessionModelFactory.create_async()

        await user_session_repository.purge(user.id)

        stmt = select(UserSessionModel.id)
        session_ids = set((await async_session_db.execute(stmt)).scalars().all())
        assert session_ids == {other_user_session_db.id}

    async def test__delete_expired(
        self,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        user_session_repository: UserSessionRepository,
    ) -> None:
        expired_db = await UserSessionModelFactory.create_async(
            user_id=user.id,
            expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
        other_user_expired_db = await UserSessionModelFactory.create_async(
            expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )

        await user_session_repository.delete_expired(user.id)

        stmt = select(UserSessionModel.id)
        session_ids = set((await async_session_db.execute(stmt)).scalars().all())
        assert expired_db.id not in session_ids
        assert session_ids == {user_session.id, other_user_expired_db.id}


class TestUserPushSubscriptionSQLRepository:
    async def test__upsert__create(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        user_push_subscription_repository: UserPushSubscriptionRepository,
    ) -> None:
        subscription_in = UserPushSubscriptionSetInputFactory.build()

        await user_push_subscription_repository.upsert(user_session.id, subscription_in)

        subscription_db = (await async_session_db.execute(select(UserPushSubscriptionModel))).scalar_one()
        assert subscription_db.session_id == user_session.id
        assert subscription_db.endpoint == subscription_in.endpoint
        assert subscription_db.p256dh == subscription_in.p256dh
        assert subscription_db.auth == subscription_in.auth

    async def test__upsert__replace(
        self,
        async_session_db: AsyncSession,
        user_push_subscription_repository: UserPushSubscriptionRepository,
    ) -> None:
        subscription_db = await UserPushSubscriptionModelFactory.create_async()
        subscription_id = subscription_db.id
        before = datetime.now(UTC) - timedelta(days=1)
        subscription_db.updated_at = before
        await async_session_db.flush()
        subscription_in = UserPushSubscriptionSetInputFactory.build()

        await user_push_subscription_repository.upsert(subscription_db.session_id, subscription_in)

        await async_session_db.refresh(subscription_db)
        assert subscription_db.id == subscription_id
        assert subscription_db.endpoint == subscription_in.endpoint
        assert subscription_db.p256dh == subscription_in.p256dh
        assert subscription_db.auth == subscription_in.auth
        assert subscription_db.updated_at > before

    async def test__upsert__endpoint_taken_from_another_session(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        user_push_subscription_repository: UserPushSubscriptionRepository,
    ) -> None:
        # Of another user: a shared browser
        other_subscription_db = await UserPushSubscriptionModelFactory.create_async()
        kept_subscription_db = await UserPushSubscriptionModelFactory.create_async()
        subscription_in = UserPushSubscriptionSetInputFactory.build(endpoint=other_subscription_db.endpoint)

        await user_push_subscription_repository.upsert(user_session.id, subscription_in)

        stmt = select(UserPushSubscriptionModel.session_id, UserPushSubscriptionModel.endpoint)
        rows = {(session_id, endpoint) for session_id, endpoint in (await async_session_db.execute(stmt)).all()}
        assert rows == {
            (user_session.id, subscription_in.endpoint),
            (kept_subscription_db.session_id, kept_subscription_db.endpoint),
        }

    async def test__upsert__session_ended(
        self,
        user_push_subscription_repository: UserPushSubscriptionRepository,
    ) -> None:
        with pytest.raises(UserSessionNotFoundError):
            await user_push_subscription_repository.upsert(uuid.uuid4(), UserPushSubscriptionSetInputFactory.build())

    async def test__upsert__concurrent__one_endpoint(
        self,
        async_session_trans: AsyncSession,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        session_ids = [(await UserSessionModelFactory.create_async()).id for _ in range(5)]
        await async_session_trans.commit()
        subscription_in = UserPushSubscriptionSetInputFactory.build()

        async def upsert(session_id: uuid.UUID) -> None:
            async with async_session_factory() as session, session.begin():
                await UserPushSubscriptionSQLRepository(session).upsert(session_id, subscription_in)

        await asyncio.gather(*(upsert(session_id) for session_id in session_ids))

        # The last one has it, and none failed
        stmt = select(UserPushSubscriptionModel.session_id)
        assert (await async_session_trans.execute(stmt)).scalar_one() in session_ids

    async def test__upsert__concurrent__sessions_purged(
        self,
        async_session_trans: AsyncSession,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        # The endpoint moves from a session to another, while a password reset ends both
        subscription_db = await UserPushSubscriptionModelFactory.create_async()
        user_session_db = await UserSessionModelFactory.create_async()
        await async_session_trans.commit()
        subscription_in = UserPushSubscriptionSetInputFactory.build(endpoint=subscription_db.endpoint)

        async def upsert() -> None:
            async with async_session_factory() as session, session.begin():
                await UserPushSubscriptionSQLRepository(session).upsert(user_session_db.id, subscription_in)

        async with async_session_factory() as session, session.begin():
            await UserSessionSQLRepository(session).delete(user_session_db.id)
            upsert_task = asyncio.create_task(upsert())
            # Long enough for the upsert to wait on the session being deleted
            await asyncio.wait({upsert_task}, timeout=0.5)
            await UserSessionSQLRepository(session).delete(subscription_db.session_id)

        with pytest.raises(UserSessionNotFoundError):
            await upsert_task

    async def test__delete__nominal(
        self,
        async_session_db: AsyncSession,
        user_push_subscription_repository: UserPushSubscriptionRepository,
    ) -> None:
        subscription_db = await UserPushSubscriptionModelFactory.create_async()
        kept_subscription_db = await UserPushSubscriptionModelFactory.create_async()

        await user_push_subscription_repository.delete(subscription_db.session_id)

        stmt = select(UserPushSubscriptionModel.session_id)
        assert (await async_session_db.execute(stmt)).scalars().all() == [kept_subscription_db.session_id]

    async def test__get_list__nominal(
        self,
        user: User,
        user_push_subscription_repository: UserPushSubscriptionRepository,
    ) -> None:
        phone_session_db = await UserSessionModelFactory.create_async(user_id=user.id)
        laptop_session_db = await UserSessionModelFactory.create_async(user_id=user.id)
        phone_db = await UserPushSubscriptionModelFactory.create_async(session_id=phone_session_db.id)
        laptop_db = await UserPushSubscriptionModelFactory.create_async(session_id=laptop_session_db.id)
        await UserPushSubscriptionModelFactory.create_async()  # another user's

        subscriptions = await user_push_subscription_repository.get_list(user.id, limit=10)

        assert {subscription.id: subscription for subscription in subscriptions} == {
            phone_db.id: phone_db.to_entity(),
            laptop_db.id: laptop_db.to_entity(),
        }

    @pytest.mark.parametrize("user_session", [{"expires_at": datetime.now(UTC) - timedelta(seconds=1)}], indirect=True)
    async def test__get_list__session_expired(
        self,
        user: User,
        user_session: UserSession,
        user_push_subscription_repository: UserPushSubscriptionRepository,
    ) -> None:
        await UserPushSubscriptionModelFactory.create_async(session_id=user_session.id)

        assert await user_push_subscription_repository.get_list(user.id, limit=10) == []

    async def test__get_list__limit(
        self,
        async_session_db: AsyncSession,
        user: User,
        user_push_subscription_repository: UserPushSubscriptionRepository,
    ) -> None:
        old_session_db = await UserSessionModelFactory.create_async(user_id=user.id)
        recent_session_db = await UserSessionModelFactory.create_async(user_id=user.id)
        old_db = await UserPushSubscriptionModelFactory.create_async(session_id=old_session_db.id)
        recent_db = await UserPushSubscriptionModelFactory.create_async(session_id=recent_session_db.id)
        old_db.updated_at = datetime.now(UTC) - timedelta(days=1)
        await async_session_db.flush()

        subscriptions = await user_push_subscription_repository.get_list(user.id, limit=1)

        assert [subscription.id for subscription in subscriptions] == [recent_db.id]

    async def test__delete_by_endpoint__nominal(
        self,
        async_session_db: AsyncSession,
        user_push_subscription_repository: UserPushSubscriptionRepository,
    ) -> None:
        gone_db = await UserPushSubscriptionModelFactory.create_async()
        kept_db = await UserPushSubscriptionModelFactory.create_async()

        await user_push_subscription_repository.delete_by_endpoint(gone_db.endpoint)

        subscription_ids = await async_session_db.scalars(select(UserPushSubscriptionModel.id))
        assert set(subscription_ids) == {kept_db.id}
