from museflow.application.inputs.user import UserCreateInput
from museflow.application.ports.identity import IdentityProviderPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.enums import Locale
from museflow.domain.exceptions import UserIdentityEmailUntrustedError
from museflow.domain.exceptions import UserInactiveError
from museflow.domain.exceptions import UserRegistrationNotAllowedError


async def authenticate_user_identity(
    code: str,
    code_verifier: str,
    nonce: str,
    redirect_uri: str,
    locale: Locale,
    allowed_emails: frozenset[str] | None,
    uow: UnitOfWorkPort,
    identity_provider: IdentityProviderPort,
) -> User:
    """Authenticates a user with their account at an identity provider, creating theirs at the first login.

    An identity already known logs in, whatever its email has become at the provider. A new one is linked to the
    account of its email, or opens one without a password, only if the provider hosts the address: otherwise its
    former owner could enter the account, and stay linked to it after the real one took it back with a password reset.

    Args:
        locale: The language of the account, if this login creates it.
        allowed_emails: The only addresses that may open an account, normalized; None allows them all.

    Raises:
        IdentityCodeInvalidError: If the provider refuses the code, or its answer is not for this login.
        IdentityProviderUnavailableError: If the provider can't answer.
        UserIdentityEmailUntrustedError: If the identity is new and its provider does not host its address.
        UserRegistrationNotAllowedError: If the address has no account and may not open one. Its owner alone sees it.
        UserAlreadyExistsError: If another login or registration opened the account meanwhile: a new try logs in.
        UserInactiveError: If the account is not active: nothing is linked to it.
    """
    identity = await identity_provider.exchange_code(
        code=code,
        code_verifier=code_verifier,
        nonce=nonce,
        redirect_uri=redirect_uri,
    )

    # One transaction: an account without a password nor an identity would be closed to its owner
    async with uow:
        user = await uow.user_identities.get_user(identity.issuer, identity.subject)

        if user is None:
            if not identity.is_email_authoritative:
                raise UserIdentityEmailUntrustedError()

            user = await uow.users.get_by_email(identity.email)

            if user is None:
                if allowed_emails is not None and identity.email not in allowed_emails:
                    raise UserRegistrationNotAllowedError()

                user = await uow.users.create(
                    UserCreateInput(email=identity.email, locale=locale),
                    hashed_password=None,
                )

            await uow.user_identities.upsert(user.id, issuer=identity.issuer, subject=identity.subject)

        # Inside the block, so that it takes the link back
        if not user.is_active:
            raise UserInactiveError()

    return user
