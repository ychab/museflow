import asyncio
import base64
import json
from collections.abc import Sequence
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Final
from urllib.parse import urlsplit

import httpx
from httpx import codes

from pydantic import SecretStr

import http_ece
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import PublicFormat
from opentelemetry.instrumentation.utils import suppress_http_instrumentation

from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.utils.push import is_push_endpoint_allowed
from museflow.domain.entities.user import UserPushSubscription
from museflow.domain.exceptions import PushSendError
from museflow.domain.exceptions import PushSubscriptionGoneError


class WebPushNotificationSender(PushNotificationSenderPort):
    """Hands each notification to the push service of the device's browser (RFC 8030), encrypted for the device alone
    (RFC 8291) and signed with the server's VAPID key (RFC 8292). A client per notification: they are rare, a pool
    would idle."""

    # How long the push service keeps a notification for a device it can't reach, a phone switched off
    _TTL: Final[timedelta] = timedelta(hours=24)
    # Of the VAPID token: the push services refuse one valid for more than 24 hours
    _TOKEN_LIFETIME: Final[timedelta] = timedelta(hours=12)

    def __init__(
        self,
        *,
        private_key: SecretStr,
        subject: str,
        allowed_origins: Sequence[str],
        timeout: float,
    ) -> None:
        """
        Args:
            private_key: 32 bytes in unpadded base64url.
        """
        self._private_key = ec.derive_private_key(
            int.from_bytes(self._decode(private_key.get_secret_value())), ec.SECP256R1()
        )
        point = self._private_key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        self._public_key = base64.urlsafe_b64encode(point).rstrip(b"=").decode()
        self._subject = subject
        self._allowed_origins = allowed_origins
        self._timeout = timeout

    async def send(self, subscription: UserPushSubscription, payload: dict[str, str]) -> None:
        # Checked when it was saved, but the allowed list may have changed since
        if not is_push_endpoint_allowed(subscription.endpoint, self._allowed_origins):
            raise PushSendError("its push service is not allowed")

        content = http_ece.encrypt(
            json.dumps(payload).encode(),
            private_key=ec.generate_private_key(ec.SECP256R1()),
            dh=self._decode(subscription.p256dh),
            auth_secret=self._decode(subscription.auth),
            version="aes128gcm",
        )
        headers = {
            "Authorization": f"vapid t={self._sign_token(subscription.endpoint)}, k={self._public_key}",
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "TTL": str(int(self._TTL.total_seconds())),
        }

        try:
            # Not traced: the span would record the endpoint, and the push service receive our trace context
            with suppress_http_instrumentation():
                # httpx's timeout bounds each step of the exchange, this one the whole of it. No redirect: it would
                # lead the server to a host never checked
                async with (
                    asyncio.timeout(self._timeout),
                    httpx.AsyncClient(timeout=self._timeout, follow_redirects=False) as client,
                ):
                    response = await client.post(subscription.endpoint, content=content, headers=headers)
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as e:
            # The type only, and no cause chained: the request it holds has the endpoint
            raise PushSendError(type(e).__name__) from None

        if response.status_code in (codes.NOT_FOUND, codes.GONE):
            raise PushSubscriptionGoneError(str(response.status_code))
        if not response.is_success:
            raise PushSendError(str(response.status_code))

    def _sign_token(self, endpoint: str) -> str:
        """The proof, for the push service of the endpoint alone, that the notification comes from this server."""
        url = urlsplit(endpoint)
        claims = {
            "aud": f"{url.scheme}://{url.netloc}",
            "exp": datetime.now(UTC) + self._TOKEN_LIFETIME,
            "sub": self._subject,
        }

        return jwt.encode(claims, self._private_key, algorithm="ES256")

    @staticmethod
    def _decode(value: str) -> bytes:
        # Unpadded, as the browsers and the settings give them: Python ignores the padding in excess
        return base64.urlsafe_b64decode(f"{value}==")
