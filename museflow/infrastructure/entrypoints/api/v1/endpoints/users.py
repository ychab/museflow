from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Form
from fastapi import status

from museflow.application.use_cases.provider_connection_list import get_provider_connections
from museflow.application.use_cases.user_authenticate import authenticate_user
from museflow.application.use_cases.user_delete import delete_user
from museflow.application.use_cases.user_email_change import change_user_email
from museflow.application.use_cases.user_email_change_confirm import confirm_user_email_change
from museflow.application.use_cases.user_identity_authenticate import authenticate_user_identity
from museflow.application.use_cases.user_password_reset import reset_user_password
from museflow.application.use_cases.user_password_reset_confirm import confirm_user_password_reset
from museflow.application.use_cases.user_password_verify import verify_user_password
from museflow.application.use_cases.user_push_subscription_delete import delete_user_push_subscription
from museflow.application.use_cases.user_push_subscription_set import set_user_push_subscription
from museflow.application.use_cases.user_register import register_user
from museflow.application.use_cases.user_registration_confirm import confirm_user_registration
from museflow.application.use_cases.user_session_create import create_user_session
from museflow.application.use_cases.user_session_delete import delete_user_session
from museflow.application.use_cases.user_session_refresh import refresh_user_session
from museflow.application.use_cases.user_update import update_user
from museflow.infrastructure.entrypoints.api.dependencies import AccessTokenClaimsDep
from museflow.infrastructure.entrypoints.api.dependencies import AccessTokenManagerDep
from museflow.infrastructure.entrypoints.api.dependencies import AuthRateLimitsDep
from museflow.infrastructure.entrypoints.api.dependencies import ClientIpDep
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import EmailTokenManagerDep
from museflow.infrastructure.entrypoints.api.dependencies import IdentityProviderDep
from museflow.infrastructure.entrypoints.api.dependencies import PasswordHasherDep
from museflow.infrastructure.entrypoints.api.dependencies import PushEndpointOriginsDep
from museflow.infrastructure.entrypoints.api.dependencies import RateLimiterDep
from museflow.infrastructure.entrypoints.api.dependencies import RefreshTokenManagerDep
from museflow.infrastructure.entrypoints.api.dependencies import RegistrationAllowedEmailsDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.dependencies import UserNotifierDep
from museflow.infrastructure.entrypoints.api.dependencies import VapidPublicKeyDep
from museflow.infrastructure.entrypoints.api.dependencies import check_email_rate_limit
from museflow.infrastructure.entrypoints.api.dependencies import check_google_login_rate_limit
from museflow.infrastructure.entrypoints.api.dependencies import forbid_caching
from museflow.infrastructure.entrypoints.api.dependencies import get_current_user
from museflow.infrastructure.entrypoints.api.dependencies import get_vapid_public_key
from museflow.infrastructure.entrypoints.api.errors import AUTHENTICATION_RESPONSES
from museflow.infrastructure.entrypoints.api.errors import EMAIL_TAKEN_RESPONSE
from museflow.infrastructure.entrypoints.api.errors import EMAIL_UNAVAILABLE_RESPONSE
from museflow.infrastructure.entrypoints.api.errors import INACTIVE_ACCOUNT_RESPONSE
from museflow.infrastructure.entrypoints.api.errors import INVALID_LINK_RESPONSE
from museflow.infrastructure.entrypoints.api.errors import PUSH_NOT_CONFIGURED_RESPONSE
from museflow.infrastructure.entrypoints.api.errors import RATE_LIMITER_UNAVAILABLE_RESPONSE
from museflow.infrastructure.entrypoints.api.errors import TOO_MANY_ATTEMPTS_RESPONSE
from museflow.infrastructure.entrypoints.api.errors import WRONG_PASSWORD_RESPONSE
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.mappers.users import to_user_push_subscription_set_input
from museflow.infrastructure.entrypoints.api.v1.mappers.users import to_user_update_input_from_password_update
from museflow.infrastructure.entrypoints.api.v1.mappers.users import to_user_update_input_from_update
from museflow.infrastructure.entrypoints.api.v1.schemas.common import SuccessResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.users import CurrentUserResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.users import PushPublicKeyResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.users import TokenRefreshRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import TokenResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserDeleteRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserEmailChangeConfirmRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserEmailChangeRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserGoogleLoginRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserLoginRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserPasswordResetConfirmRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserPasswordResetRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserPasswordUpdateRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserPushSubscriptionSetRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserRegisterConfirmRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserRegisterRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserUpdateRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserWithToken

router = APIRouter()


@router.post(
    "/register",
    name="user_register",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(check_email_rate_limit)],
    responses={
        status.HTTP_429_TOO_MANY_REQUESTS: TOO_MANY_ATTEMPTS_RESPONSE,
        status.HTTP_503_SERVICE_UNAVAILABLE: EMAIL_UNAVAILABLE_RESPONSE,
    },
)
async def register(
    register_in: UserRegisterRequest,
    allowed_emails: RegistrationAllowedEmailsDep,
    limits: AuthRateLimitsDep,
    uow: UnitOfWorkDep,
    rate_limiter: RateLimiterDep,
    notifier: UserNotifierDep,
    email_token_manager: EmailTokenManagerDep,
) -> SuccessResponse:
    """Sends the address a link that creates its account. The same answer whether the address has an account or not
    (its owner gets a notice instead), and whether it may register or not (it gets nothing)."""
    await register_user(
        email=register_in.email,
        locale=register_in.locale,
        allowed_emails=allowed_emails,
        limits=limits,
        uow=uow,
        rate_limiter=rate_limiter,
        notifier=notifier,
        email_token_manager=email_token_manager,
    )

    return SuccessResponse(message="Check your mailbox to go on")


# Accepted risk: no rate limit. A secret of 256 random bits can't be guessed, and a wrong one costs an indexed query:
# the password is hashed only for a valid link
@router.post(
    "/register/confirm",
    name="user_register_confirm",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(forbid_caching)],
    responses={
        status.HTTP_400_BAD_REQUEST: INVALID_LINK_RESPONSE,
        status.HTTP_409_CONFLICT: EMAIL_TAKEN_RESPONSE,
    },
)
async def register_confirm(
    confirm_in: UserRegisterConfirmRequest,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    email_token_manager: EmailTokenManagerDep,
    access_token_manager: AccessTokenManagerDep,
    refresh_token_manager: RefreshTokenManagerDep,
) -> UserWithToken:
    """Creates the account of the link's address, with the password its owner chooses, and logs them in."""
    user = await confirm_user_registration(
        token=confirm_in.token,
        password=confirm_in.password,
        uow=uow,
        password_hasher=password_hasher,
        email_token_manager=email_token_manager,
    )
    tokens = await create_user_session(
        user=user,
        uow=uow,
        access_token_manager=access_token_manager,
        refresh_token_manager=refresh_token_manager,
    )

    return UserWithToken.from_user_tokens(UserResponse.model_validate(user), tokens)


@router.post(
    "/password/reset",
    name="user_password_reset",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(check_email_rate_limit)],
    responses={
        status.HTTP_429_TOO_MANY_REQUESTS: TOO_MANY_ATTEMPTS_RESPONSE,
        status.HTTP_503_SERVICE_UNAVAILABLE: EMAIL_UNAVAILABLE_RESPONSE,
    },
)
async def password_reset(
    reset_in: UserPasswordResetRequest,
    limits: AuthRateLimitsDep,
    uow: UnitOfWorkDep,
    rate_limiter: RateLimiterDep,
    notifier: UserNotifierDep,
    email_token_manager: EmailTokenManagerDep,
) -> SuccessResponse:
    """Sends the address a link that sets a new password. The same answer whether the address has an account or not:
    its owner gets a notice instead."""
    await reset_user_password(
        email=reset_in.email,
        limits=limits,
        uow=uow,
        rate_limiter=rate_limiter,
        notifier=notifier,
        email_token_manager=email_token_manager,
    )

    return SuccessResponse(message="Check your mailbox to go on")


# Accepted risk: no rate limit. A secret of 256 random bits can't be guessed, and a wrong one costs an indexed query:
# the password is hashed only for a valid link
@router.post(
    "/password/reset/confirm",
    name="user_password_reset_confirm",
    dependencies=[Depends(forbid_caching)],
    responses={
        status.HTTP_400_BAD_REQUEST: INVALID_LINK_RESPONSE,
        status.HTTP_403_FORBIDDEN: INACTIVE_ACCOUNT_RESPONSE,
    },
)
async def password_reset_confirm(
    confirm_in: UserPasswordResetConfirmRequest,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    email_token_manager: EmailTokenManagerDep,
    notifier: UserNotifierDep,
    access_token_manager: AccessTokenManagerDep,
    refresh_token_manager: RefreshTokenManagerDep,
) -> UserWithToken:
    """Sets the password the owner of the link's address chooses, ends every session of the account, and logs them in
    again."""
    user = await confirm_user_password_reset(
        token=confirm_in.token,
        password=confirm_in.new_password,
        uow=uow,
        password_hasher=password_hasher,
        email_token_manager=email_token_manager,
        notifier=notifier,
    )
    tokens = await create_user_session(
        user=user,
        uow=uow,
        access_token_manager=access_token_manager,
        refresh_token_manager=refresh_token_manager,
    )

    return UserWithToken.from_user_tokens(UserResponse.model_validate(user), tokens)


@router.post(
    "/login",
    name="user_login",
    dependencies=[Depends(forbid_caching)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ProblemDetails, "description": "The email or the password is wrong"},
        status.HTTP_403_FORBIDDEN: INACTIVE_ACCOUNT_RESPONSE,
        status.HTTP_429_TOO_MANY_REQUESTS: TOO_MANY_ATTEMPTS_RESPONSE,
        status.HTTP_503_SERVICE_UNAVAILABLE: RATE_LIMITER_UNAVAILABLE_RESPONSE,
    },
)
async def login(
    user_in: Annotated[UserLoginRequest, Form()],
    client_ip: ClientIpDep,
    limits: AuthRateLimitsDep,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    access_token_manager: AccessTokenManagerDep,
    refresh_token_manager: RefreshTokenManagerDep,
    rate_limiter: RateLimiterDep,
) -> UserWithToken:
    user = await authenticate_user(
        email=user_in.username,
        password=user_in.password,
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


@router.post(
    "/login/google",
    name="user_login_google",
    dependencies=[Depends(check_google_login_rate_limit), Depends(forbid_caching)],
    responses={
        status.HTTP_400_BAD_REQUEST: {
            "model": ProblemDetails,
            "description": "Google refuses the code, or its answer is for another login",
        },
        status.HTTP_403_FORBIDDEN: {
            "model": ProblemDetails,
            "description": "Google does not host the address, it may not open an account, or its account is inactive",
        },
        status.HTTP_409_CONFLICT: {
            "model": ProblemDetails,
            "description": "The login with Google is not configured, or the account was opened meanwhile: try again",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: TOO_MANY_ATTEMPTS_RESPONSE,
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ProblemDetails,
            "description": "Google or the rate limiter is unavailable",
        },
    },
)
async def login_google(
    login_in: UserGoogleLoginRequest,
    allowed_emails: RegistrationAllowedEmailsDep,
    uow: UnitOfWorkDep,
    identity_provider: IdentityProviderDep,
    access_token_manager: AccessTokenManagerDep,
    refresh_token_manager: RefreshTokenManagerDep,
) -> UserWithToken:
    """Logs in with Google. The first login links the account of the same address, or opens one without a password, if
    Google hosts the address (Gmail, Google Workspace)."""
    user = await authenticate_user_identity(
        code=login_in.code,
        code_verifier=login_in.code_verifier,
        nonce=login_in.nonce,
        redirect_uri=login_in.redirect_uri,
        locale=login_in.locale,
        allowed_emails=allowed_emails,
        uow=uow,
        identity_provider=identity_provider,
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
@router.post(
    "/token/refresh",
    name="user_token_refresh",
    dependencies=[Depends(forbid_caching)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ProblemDetails,
            "description": "The refresh token is unknown, already used or expired: log in again",
        }
    },
)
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
    responses=AUTHENTICATION_RESPONSES,
)
async def logout(claims: AccessTokenClaimsDep, uow: UnitOfWorkDep) -> None:
    await delete_user_session(session_id=claims.session_id, uow=uow)
    return None


@router.get("/me", name="user_me_get", responses=AUTHENTICATION_RESPONSES)
async def get_current_user_info(current_user: CurrentUserDep, uow: UnitOfWorkDep) -> CurrentUserResponse:
    connections = await get_provider_connections(user=current_user, uow=uow)
    return CurrentUserResponse.from_user(current_user, connections)


@router.patch(
    "/me",
    name="user_me_update",
    responses={
        **AUTHENTICATION_RESPONSES,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, or the account would keep too many client settings",
        },
    },
)
async def update_current_user(
    update_in: UserUpdateRequest,
    current_user: CurrentUserDep,
    claims: AccessTokenClaimsDep,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    notifier: UserNotifierDep,
) -> CurrentUserResponse:
    """Changes what guards nothing, without the current password: the email and the password have their own routes."""
    user = await update_user(
        user=current_user,
        user_in=to_user_update_input_from_update(update_in),
        keep_session_id=claims.session_id,
        uow=uow,
        password_hasher=password_hasher,
        notifier=notifier,
    )

    connections = await get_provider_connections(user=user, uow=uow)
    return CurrentUserResponse.from_user(user, connections)


@router.post(
    "/me/email",
    name="user_me_email_change",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(check_email_rate_limit)],
    responses={
        **AUTHENTICATION_RESPONSES,
        status.HTTP_403_FORBIDDEN: WRONG_PASSWORD_RESPONSE,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, or the address is already the account's",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: TOO_MANY_ATTEMPTS_RESPONSE,
        status.HTTP_503_SERVICE_UNAVAILABLE: EMAIL_UNAVAILABLE_RESPONSE,
    },
)
async def change_current_user_email(
    email_in: UserEmailChangeRequest,
    current_user: CurrentUserDep,
    allowed_emails: RegistrationAllowedEmailsDep,
    limits: AuthRateLimitsDep,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    rate_limiter: RateLimiterDep,
    notifier: UserNotifierDep,
    email_token_manager: EmailTokenManagerDep,
) -> SuccessResponse:
    """Sends the new address a link that makes it the account's email, given the current password. The same answer
    whether the address has an account or not (its owner gets a notice instead), and whether it may register or not
    (it gets nothing)."""
    await verify_user_password(
        user=current_user,
        password=email_in.current_password,
        limits=limits,
        password_hasher=password_hasher,
        rate_limiter=rate_limiter,
    )
    await change_user_email(
        user=current_user,
        new_email=email_in.new_email,
        allowed_emails=allowed_emails,
        limits=limits,
        uow=uow,
        rate_limiter=rate_limiter,
        notifier=notifier,
        email_token_manager=email_token_manager,
    )

    return SuccessResponse(message="Check your mailbox to go on")


# No login: the link often opens on another device. Accepted risk: no rate limit. A secret of 256 random bits can't be
# guessed, and a wrong one costs an indexed query
@router.post(
    "/me/email/confirm",
    name="user_me_email_confirm",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_400_BAD_REQUEST: INVALID_LINK_RESPONSE,
        status.HTTP_403_FORBIDDEN: INACTIVE_ACCOUNT_RESPONSE,
        status.HTTP_409_CONFLICT: EMAIL_TAKEN_RESPONSE,
    },
)
async def confirm_current_user_email(
    confirm_in: UserEmailChangeConfirmRequest,
    uow: UnitOfWorkDep,
    email_token_manager: EmailTokenManagerDep,
    notifier: UserNotifierDep,
) -> None:
    """Makes the link's address the email of the account that asked for it. The sessions go on."""
    await confirm_user_email_change(
        token=confirm_in.token,
        uow=uow,
        email_token_manager=email_token_manager,
        notifier=notifier,
    )
    return None


@router.put(
    "/me/password",
    name="user_me_password_update",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        **AUTHENTICATION_RESPONSES,
        status.HTTP_403_FORBIDDEN: WRONG_PASSWORD_RESPONSE,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, or the new password is the current one",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: TOO_MANY_ATTEMPTS_RESPONSE,
        status.HTTP_503_SERVICE_UNAVAILABLE: RATE_LIMITER_UNAVAILABLE_RESPONSE,
    },
)
async def update_current_user_password(
    password_in: UserPasswordUpdateRequest,
    current_user: CurrentUserDep,
    claims: AccessTokenClaimsDep,
    limits: AuthRateLimitsDep,
    uow: UnitOfWorkDep,
    password_hasher: PasswordHasherDep,
    rate_limiter: RateLimiterDep,
    notifier: UserNotifierDep,
) -> None:
    """Changes the password, given the current one. The other sessions end: the one asking stays logged in."""
    await verify_user_password(
        user=current_user,
        password=password_in.current_password,
        limits=limits,
        password_hasher=password_hasher,
        rate_limiter=rate_limiter,
    )
    await update_user(
        user=current_user,
        user_in=to_user_update_input_from_password_update(password_in),
        keep_session_id=claims.session_id,
        uow=uow,
        password_hasher=password_hasher,
        notifier=notifier,
    )
    return None


@router.get(
    "/me/push-subscription/public-key",
    name="user_me_push_public_key_get",
    dependencies=[Depends(get_current_user)],
    responses={**AUTHENTICATION_RESPONSES, status.HTTP_409_CONFLICT: PUSH_NOT_CONFIGURED_RESPONSE},
)
async def get_push_public_key(public_key: VapidPublicKeyDep) -> PushPublicKeyResponse:
    return PushPublicKeyResponse(public_key=public_key)


@router.put(
    "/me/push-subscription",
    name="user_me_push_subscription_set",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(get_current_user), Depends(get_vapid_public_key)],
    responses={
        **AUTHENTICATION_RESPONSES,
        status.HTTP_409_CONFLICT: PUSH_NOT_CONFIGURED_RESPONSE,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, or the endpoint is not at a push service this server knows",
        },
    },
)
async def set_current_push_subscription(
    subscription_in: UserPushSubscriptionSetRequest,
    claims: AccessTokenClaimsDep,
    allowed_origins: PushEndpointOriginsDep,
    uow: UnitOfWorkDep,
) -> None:
    """Pushes the user's notifications to this device, until its session ends. Replaces the session's previous
    subscription, and takes the endpoint from any other session: send it after each login and each time the app
    opens."""
    await set_user_push_subscription(
        session_id=claims.session_id,
        subscription_in=to_user_push_subscription_set_input(subscription_in),
        allowed_origins=allowed_origins,
        uow=uow,
    )
    return None


@router.delete(
    "/me/push-subscription",
    name="user_me_push_subscription_delete",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(get_current_user)],
    responses=AUTHENTICATION_RESPONSES,
)
async def delete_current_push_subscription(claims: AccessTokenClaimsDep, uow: UnitOfWorkDep) -> None:
    """Stops the notifications of this device; the same answer when it had none."""
    await delete_user_push_subscription(session_id=claims.session_id, uow=uow)
    return None


# The password goes in a body: RFC 9110 gives a DELETE body no meaning, but nginx and the clients pass it, and a query
# string would land in the access logs
@router.delete(
    "/me",
    name="user_delete",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        **AUTHENTICATION_RESPONSES,
        status.HTTP_403_FORBIDDEN: WRONG_PASSWORD_RESPONSE,
        status.HTTP_429_TOO_MANY_REQUESTS: TOO_MANY_ATTEMPTS_RESPONSE,
        status.HTTP_503_SERVICE_UNAVAILABLE: RATE_LIMITER_UNAVAILABLE_RESPONSE,
    },
)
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
