from unittest import mock

import pytest

from museflow.application.use_cases.user_identity_authenticate import authenticate_user_identity
from museflow.domain.entities.user import User
from museflow.domain.enums import Locale
from museflow.domain.exceptions import UserIdentityEmailUntrustedError
from museflow.domain.exceptions import UserInactiveError
from museflow.domain.exceptions import UserRegistrationNotAllowedError
from museflow.domain.value_objects.user import ExternalIdentity

from tests.unit.factories.value_objects.user import ExternalIdentityFactory


class TestAuthenticateUserIdentityUseCase:
    @pytest.fixture
    def identity(self, request: pytest.FixtureRequest) -> ExternalIdentity:
        return ExternalIdentityFactory.build(**getattr(request, "param", {}))

    async def test__exchange__outside_any_block(
        self,
        identity: ExternalIdentity,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_user_identity_repository: mock.AsyncMock,
        mock_identity_provider: mock.AsyncMock,
    ) -> None:
        blocks_open: list[bool] = []

        async def exchange_code(**kwargs: str) -> ExternalIdentity:
            blocks_open.append(mock_uow.block_open)
            return identity

        mock_identity_provider.exchange_code.side_effect = exchange_code
        mock_user_identity_repository.get_user.return_value = user

        await authenticate_user_identity(
            code="code",
            code_verifier="verifier",
            nonce="nonce",
            redirect_uri="https://app.example.com/login/google",
            locale=Locale.EN,
            allowed_emails=None,
            uow=mock_uow,
            identity_provider=mock_identity_provider,
        )

        assert blocks_open == [False]

    @pytest.mark.parametrize("identity", [{"is_email_authoritative": False}], indirect=True)
    async def test__email_untrusted(
        self,
        identity: ExternalIdentity,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_user_identity_repository: mock.AsyncMock,
        mock_identity_provider: mock.AsyncMock,
    ) -> None:
        mock_identity_provider.exchange_code.return_value = identity
        mock_user_identity_repository.get_user.return_value = None

        with pytest.raises(UserIdentityEmailUntrustedError):
            await authenticate_user_identity(
                code="code",
                code_verifier="verifier",
                nonce="nonce",
                redirect_uri="https://app.example.com/login/google",
                locale=Locale.EN,
                allowed_emails=None,
                uow=mock_uow,
                identity_provider=mock_identity_provider,
            )

        # Neither linked nor created
        mock_user_repository.create.assert_not_awaited()
        mock_user_identity_repository.upsert.assert_not_awaited()

    async def test__allowed_emails__off_the_list(
        self,
        identity: ExternalIdentity,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_user_identity_repository: mock.AsyncMock,
        mock_identity_provider: mock.AsyncMock,
    ) -> None:
        mock_identity_provider.exchange_code.return_value = identity
        mock_user_identity_repository.get_user.return_value = None
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserRegistrationNotAllowedError):
            await authenticate_user_identity(
                code="code",
                code_verifier="verifier",
                nonce="nonce",
                redirect_uri="https://app.example.com/login/google",
                locale=Locale.EN,
                allowed_emails=frozenset({"allowed@example.com"}),
                uow=mock_uow,
                identity_provider=mock_identity_provider,
            )

        mock_user_repository.create.assert_not_awaited()

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__inactive__identity_known(
        self,
        identity: ExternalIdentity,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_user_identity_repository: mock.AsyncMock,
        mock_identity_provider: mock.AsyncMock,
    ) -> None:
        mock_identity_provider.exchange_code.return_value = identity
        mock_user_identity_repository.get_user.return_value = user

        with pytest.raises(UserInactiveError):
            await authenticate_user_identity(
                code="code",
                code_verifier="verifier",
                nonce="nonce",
                redirect_uri="https://app.example.com/login/google",
                locale=Locale.EN,
                allowed_emails=None,
                uow=mock_uow,
                identity_provider=mock_identity_provider,
            )
