from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import status
from fastapi.security import OAuth2PasswordRequestForm

from museflow.application.inputs.user import UserCreateInput
from museflow.application.use_cases.user_authenticate import authenticate_user
from museflow.application.use_cases.user_create import create_user
from museflow.application.use_cases.user_delete import delete_user
from museflow.application.use_cases.user_password_verify import verify_user_password
from museflow.application.use_cases.user_session_create import create_user_session
from museflow.application.use_cases.user_session_delete import delete_user_session
from museflow.application.use_cases.user_session_refresh import refresh_user_session
from museflow.application.use_cases.user_update import update_user
from museflow.infrastructure.entrypoints.api.dependencies import AccessTokenClaimsDep
from museflow.infrastructure.entrypoints.api.dependencies import AccessTokenManagerDep
from museflow.infrastructure.entrypoints.api.dependencies import AuthRateLimitsDep
from museflow.infrastructure.entrypoints.api.dependencies import ClientIpDep
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import PasswordHasherDep
from museflow.infrastructure.entrypoints.api.dependencies import RateLimiterDep
from museflow.infrastructure.entrypoints.api.dependencies import RefreshTokenManagerDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.dependencies import check_registration_rate_limit
from museflow.infrastructure.entrypoints.api.dependencies import forbid_caching
from museflow.infrastructure.entrypoints.api.dependencies import get_current_user
from museflow.infrastructure.entrypoints.api.v1.mappers.users import to_user_update_input
from museflow.infrastructure.entrypoints.api.v1.schemas.users import TokenRefreshRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import TokenResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserDeleteRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserUpdateRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserWithToken

router = APIRouter()


@router.post(
    "/register",
    name="user_register",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(check_registration_rate_limit), Depends(forbid_caching)],
)
async def register(
    user_in: UserCreateInput,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    access_token_manager: AccessTokenManagerDep,
    refresh_token_manager: RefreshTokenManagerDep,
) -> UserWithToken:
    user = await create_user(
        user_in=user_in,
        uow=uow,
        password_hasher=password_hasher,
    )
    tokens = await create_user_session(
        user=user,
        uow=uow,
        access_token_manager=access_token_manager,
        refresh_token_manager=refresh_token_manager,
    )

    return UserWithToken.from_user_tokens(UserResponse.model_validate(user), tokens)


@router.post("/login", name="user_login", dependencies=[Depends(forbid_caching)])
async def login(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    client_ip: ClientIpDep,
    limits: AuthRateLimitsDep,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    access_token_manager: AccessTokenManagerDep,
    refresh_token_manager: RefreshTokenManagerDep,
    rate_limiter: RateLimiterDep,
) -> UserWithToken:
    user = await authenticate_user(
        email=form_data.username,
        password=form_data.password,
        client_ip=client_ip,
        limits=limits,
        uow=uow,
        password_hasher=password_hasher,
        rate_limiter=rate_limiter,
    )
    tokens = await create_user_session(
        user=user,
        uow=uow,
        access_token_manager=access_token_manager,
        refresh_token_manager=refresh_token_manager,
    )

    return UserWithToken.from_user_tokens(UserResponse.model_validate(user), tokens)


# Accepted risk: no rate limit. A secret of 256 random bits can't be guessed and a wrong one ends no session: an
# attempt only costs two indexed queries
@router.post("/token/refresh", name="user_token_refresh", dependencies=[Depends(forbid_caching)])
async def refresh_token(
    token_in: TokenRefreshRequest,
    uow: UnitOfWorkDep,
    access_token_manager: AccessTokenManagerDep,
    refresh_token_manager: RefreshTokenManagerDep,
) -> TokenResponse:
    """Swaps a refresh token for a new pair. Send each refresh token once, one refresh at a time: a token sent twice
    ends its session."""
    tokens = await refresh_user_session(
        refresh_token=token_in.refresh_token,
        uow=uow,
        access_token_manager=access_token_manager,
        refresh_token_manager=refresh_token_manager,
    )

    return TokenResponse.from_tokens(tokens)


# The current user is only a guard: a session that already ended gets the same 401 as any other request
@router.post(
    "/logout",
    name="user_logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(get_current_user)],
)
async def logout(claims: AccessTokenClaimsDep, uow: UnitOfWorkDep) -> None:
    await delete_user_session(session_id=claims.session_id, uow=uow)
    return None


@router.get("/me", name="user_me")
async def get_current_user_info(current_user: CurrentUserDep) -> UserResponse:
    return UserResponse.model_validate(current_user)


@router.patch("/me", name="user_me")
async def update_current_user(
    user_in: UserUpdateRequest,
    current_user: CurrentUserDep,
    claims: AccessTokenClaimsDep,
    limits: AuthRateLimitsDep,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    rate_limiter: RateLimiterDep,
) -> UserResponse:
    """Changes the email or the password, given the current password. A new password ends the other sessions: the
    one asking stays logged in."""
    await verify_user_password(
        user=current_user,
        password=user_in.current_password,
        limits=limits,
        password_hasher=password_hasher,
        rate_limiter=rate_limiter,
    )
    updated_user = await update_user(
        user=current_user,
        user_in=to_user_update_input(user_in),
        keep_session_id=claims.session_id,
        uow=uow,
        password_hasher=password_hasher,
    )

    return UserResponse.model_validate(updated_user)


# The password goes in a body: RFC 9110 gives a DELETE body no meaning, but nginx and the clients pass it, and a query
# string would land in the access logs
@router.delete("/me", name="user", status_code=status.HTTP_204_NO_CONTENT)
async def delete_current_user(
    user_in: UserDeleteRequest,
    current_user: CurrentUserDep,
    limits: AuthRateLimitsDep,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    rate_limiter: RateLimiterDep,
) -> None:
    """Deletes the account and all of its data, given the current password, in a JSON body."""
    await verify_user_password(
        user=current_user,
        password=user_in.current_password,
        limits=limits,
        password_hasher=password_hasher,
        rate_limiter=rate_limiter,
    )
    await delete_user(user_id=current_user.id, uow=uow)
    return None
