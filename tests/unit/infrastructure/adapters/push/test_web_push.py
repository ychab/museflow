import asyncio
import base64
import json
import os
from typing import Final

import httpx

from pydantic import SecretStr

import http_ece
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import PublicFormat
from opentelemetry.instrumentation.utils import is_http_instrumentation_enabled
from pytest_httpx import HTTPXMock

from museflow.domain.entities.user import UserPushSubscription
from museflow.domain.exceptions import PushSendError
from museflow.infrastructure.adapters.push.web_push import WebPushNotificationSender

from tests.unit.factories.entities.user import UserPushSubscriptionFactory


class TestWebPushNotificationSender:
    ENDPOINT: Final[str] = "https://push.example.com/send/device-secret"
    PAYLOAD: Final[dict[str, str]] = {"kind": "taste_build", "job_id": "42", "status": "done"}

    @pytest.fixture
    def push_sender(self) -> WebPushNotificationSender:
        return WebPushNotificationSender(
            private_key=SecretStr("IvxiRA7VvgSuA-T35zmogO11s4t5X2qdLjzUnWfuNgs"),
            subject="mailto:admin@example.com",
            allowed_origins=["https://push.example.com"],
            timeout=0.1,
        )

    @pytest.fixture
    def device_key(self) -> ec.EllipticCurvePrivateKey:
        return ec.generate_private_key(ec.SECP256R1())

    @pytest.fixture
    def device_auth(self) -> bytes:
        return os.urandom(16)

    @pytest.fixture
    def subscription(self, device_key: ec.EllipticCurvePrivateKey, device_auth: bytes) -> UserPushSubscription:
        point = device_key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        return UserPushSubscriptionFactory.build(
            endpoint=self.ENDPOINT,
            p256dh=base64.urlsafe_b64encode(point).rstrip(b"=").decode(),
            auth=base64.urlsafe_b64encode(device_auth).rstrip(b"=").decode(),
        )

    async def test__send__nominal(
        self,
        push_sender: WebPushNotificationSender,
        subscription: UserPushSubscription,
        device_key: ec.EllipticCurvePrivateKey,
        device_auth: bytes,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(method="POST", url=self.ENDPOINT, status_code=201)

        await push_sender.send(subscription, self.PAYLOAD)

        [request] = httpx_mock.get_requests()
        assert request.headers["TTL"] == "86400"
        assert request.headers["Content-Encoding"] == "aes128gcm"
        # What the browser does: only the device's keys open it
        content = http_ece.decrypt(
            request.content, private_key=device_key, auth_secret=device_auth, version="aes128gcm"
        )
        assert json.loads(content) == self.PAYLOAD
        # What the push service does: the token is checked with the key next to it
        scheme, token, key = request.headers["Authorization"].split(" ")
        assert scheme == "vapid"
        public_key = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), base64.urlsafe_b64decode(f"{key.removeprefix('k=')}=")
        )
        claims = jwt.decode(
            token.removeprefix("t=").removesuffix(","),
            public_key,
            algorithms=["ES256"],
            audience="https://push.example.com",
        )
        assert claims["sub"] == "mailto:admin@example.com"

    async def test__send__origin_no_longer_allowed(
        self,
        push_sender: WebPushNotificationSender,
        httpx_mock: HTTPXMock,
    ) -> None:
        subscription = UserPushSubscriptionFactory.build(endpoint="http://10.0.0.1/admin")

        with pytest.raises(PushSendError, match="not allowed"):
            await push_sender.send(subscription, self.PAYLOAD)

        assert httpx_mock.get_requests() == []

    async def test__send__redirect_not_followed(
        self,
        push_sender: WebPushNotificationSender,
        subscription: UserPushSubscription,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(status_code=307, headers={"Location": "http://10.0.0.1/admin"})

        with pytest.raises(PushSendError, match="307"):
            await push_sender.send(subscription, self.PAYLOAD)

        assert len(httpx_mock.get_requests()) == 1

    async def test__send__network_error__endpoint_hidden(
        self,
        push_sender: WebPushNotificationSender,
        subscription: UserPushSubscription,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_exception(httpx.ConnectError(f"No route to {self.ENDPOINT}"))

        with pytest.raises(PushSendError) as exc_info:
            await push_sender.send(subscription, self.PAYLOAD)

        assert str(exc_info.value) == "ConnectError"
        # Nothing chained either, which a traceback would print
        assert exc_info.value.__cause__ is None
        assert exc_info.value.__suppress_context__

    async def test__send__too_slow(
        self,
        push_sender: WebPushNotificationSender,
        subscription: UserPushSubscription,
        httpx_mock: HTTPXMock,
    ) -> None:
        async def answer_late(request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(5)
            return httpx.Response(status_code=201)

        httpx_mock.add_callback(answer_late)

        with pytest.raises(PushSendError, match="TimeoutError"):
            await push_sender.send(subscription, self.PAYLOAD)

    async def test__send__not_traced(
        self,
        push_sender: WebPushNotificationSender,
        subscription: UserPushSubscription,
        httpx_mock: HTTPXMock,
    ) -> None:
        traced: list[bool] = []

        def answer(request: httpx.Request) -> httpx.Response:
            traced.append(is_http_instrumentation_enabled())
            return httpx.Response(status_code=201)

        httpx_mock.add_callback(answer)

        await push_sender.send(subscription, self.PAYLOAD)

        assert traced == [False]
        assert is_http_instrumentation_enabled()
