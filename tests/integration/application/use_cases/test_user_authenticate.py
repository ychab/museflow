from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.user_authenticate import authenticate_user
from museflow.domain.entities.user import User
from museflow.domain.types import RateLimits


class TestAuthenticateUserUseCase:
    async def test__authenticate__nominal(
        self,
        auth_rate_limits: RateLimits,
        uow: UnitOfWorkPort,
        user: User,
        password_hasher: PasswordHasherPort,
        rate_limiter: RateLimiterPort,
    ) -> None:
        user_auth = await authenticate_user(
            email=user.email,
            password="testtest",
            client_ip="203.0.113.7",
            limits=auth_rate_limits,
            uow=uow,
            password_hasher=password_hasher,
            rate_limiter=rate_limiter,
        )
        assert user_auth is not None
        assert user_auth.email == user.email
