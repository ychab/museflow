import base64
import json
import os
import uuid

import http_ece
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import PublicFormat

from museflow.application.ports.push import PushNotificationSenderPort

from tests.integration.utils.wiremock import WireMockContext
from tests.unit.factories.entities.user import UserPushSubscriptionFactory


@pytest.mark.wiremock("spotify")
class TestWebPushNotificationSender:
    async def test__send__nominal(
        self,
        push_sender: PushNotificationSenderPort,
        spotify_wiremock: WireMockContext,
    ) -> None:
        origin = os.environ["WIREMOCK_SPOTIFY_ADMIN_URL"]
        path = f"/push/{uuid.uuid4()}"
        spotify_wiremock.create_mapping(method="POST", url_path=path, status=201)
        device_key = ec.generate_private_key(ec.SECP256R1())
        device_point = device_key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        device_auth = os.urandom(16)
        subscription = UserPushSubscriptionFactory.build(
            endpoint=f"{origin}{path}",
            p256dh=base64.urlsafe_b64encode(device_point).rstrip(b"=").decode(),
            auth=base64.urlsafe_b64encode(device_auth).rstrip(b"=").decode(),
        )
        payload = {"kind": "taste_build", "job_id": "42", "status": "done"}

        await push_sender.send(subscription, payload)

        [request] = spotify_wiremock.get_requests(path)
        headers = {name.lower(): value for name, value in request["headers"].items()}
        assert headers["ttl"] == "86400"
        assert headers["content-encoding"] == "aes128gcm"
        # What the browser does: only the device's keys open it
        content = http_ece.decrypt(
            base64.b64decode(request["bodyAsBase64"]),
            private_key=device_key,
            auth_secret=device_auth,
            version="aes128gcm",
        )
        assert json.loads(content) == payload
        # What the push service does: the token is checked with the key next to it
        scheme, token, key = headers["authorization"].split(" ")
        assert scheme == "vapid"
        public_key = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), base64.urlsafe_b64decode(f"{key.removeprefix('k=')}=")
        )
        claims = jwt.decode(
            token.removeprefix("t=").removesuffix(","), public_key, algorithms=["ES256"], audience=origin
        )
        assert claims["sub"] == "mailto:admin@example.com"
