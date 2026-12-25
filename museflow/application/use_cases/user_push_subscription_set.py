import uuid
from collections.abc import Sequence

from museflow.application.inputs.user import UserPushSubscriptionSetInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.utils.push import is_push_endpoint_allowed
from museflow.domain.exceptions import PushEndpointRefusedError


async def set_user_push_subscription(
    session_id: uuid.UUID,
    subscription_in: UserPushSubscriptionSetInput,
    allowed_origins: Sequence[str],
    uow: UnitOfWorkPort,
) -> None:
    """Makes the subscription the session's only one: the device it logged in on gets the notifications of its user.

    Raises:
        PushEndpointRefusedError: If the endpoint is not at an allowed origin.
        UserSessionNotFoundError: If the session ended meanwhile.
    """
    if not is_push_endpoint_allowed(subscription_in.endpoint, allowed_origins):
        raise PushEndpointRefusedError("The endpoint is not at an allowed push service")

    async with uow:
        await uow.user_push_subscriptions.upsert(session_id, subscription_in)
