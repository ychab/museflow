import uuid
from unittest import mock

import pytest

from museflow.application.use_cases.user_push_subscription_set import set_user_push_subscription
from museflow.domain.exceptions import PushEndpointRefusedError

from tests.unit.factories.inputs.user import UserPushSubscriptionSetInputFactory


class TestSetUserPushSubscriptionUseCase:
    async def test__endpoint_refused(
        self,
        mock_uow: mock.AsyncMock,
        mock_user_push_subscription_repository: mock.AsyncMock,
    ) -> None:
        endpoint = "https://evil.example.net/secret-path"

        with pytest.raises(PushEndpointRefusedError) as exc_info:
            await set_user_push_subscription(
                session_id=uuid.uuid4(),
                subscription_in=UserPushSubscriptionSetInputFactory.build(endpoint=endpoint),
                allowed_origins=["https://push.example.com"],
                uow=mock_uow,
            )

        assert "secret-path" not in str(exc_info.value)
        mock_user_push_subscription_repository.upsert.assert_not_awaited()
