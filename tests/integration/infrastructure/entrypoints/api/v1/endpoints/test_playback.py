import uuid

from fastapi import status
from httpx import AsyncClient

import pytest

from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.api.main import app

from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.utils.wiremock import WireMockContext


class TestPlaybackPlay:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("playback_play")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.post(url, params={"provider": "spotify"}, json={"track_id": str(uuid.uuid4())})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.wiremock("spotify")
    @pytest.mark.usefixtures("spotify_settings_wiremock")
    async def test__nominal(
        self,
        url: str,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(
            user_id=user.id,
            provider_links=[{"provider": "spotify", "provider_id": "6rqhFgbbKwnb9MLmUQDhG6"}],
        )

        response = await async_client.post(
            url, params={"provider": "spotify"}, json={"track_id": str(user_track_db.id)}
        )

        # WireMock answers the command for this track only: any other one gets a 404, so a 409 here
        assert response.status_code == status.HTTP_204_NO_CONTENT

    @pytest.mark.wiremock("spotify")
    @pytest.mark.usefixtures("spotify_settings_wiremock")
    async def test__position(
        self,
        url: str,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(
            user_id=user.id,
            provider_links=[{"provider": "spotify", "provider_id": "6rqhFgbbKwnb9MLmUQDhG6"}],
        )

        response = await async_client.post(
            url, params={"provider": "spotify"}, json={"track_id": str(user_track_db.id), "position_ms": 42_000}
        )

        # WireMock answers this position of the track only: any other one gets a 404, so a 409 here
        assert response.status_code == status.HTTP_204_NO_CONTENT

    async def test__position__negative(
        self,
        url: str,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(
            url, params={"provider": "spotify"}, json={"track_id": str(uuid.uuid4()), "position_ms": -1}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    async def test__position__too_far(
        self,
        url: str,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(
            url, params={"provider": "spotify"}, json={"track_id": str(uuid.uuid4()), "position_ms": 86_400_001}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    @pytest.mark.wiremock("spotify")
    @pytest.mark.usefixtures("spotify_settings_wiremock")
    @pytest.mark.parametrize(
        ("spotify_status", "reason", "expected_code"),
        [
            pytest.param(404, "NO_ACTIVE_DEVICE", "provider_no_active_device", id="no_active_device"),
            pytest.param(403, "PREMIUM_REQUIRED", "provider_premium_required", id="premium_required"),
            pytest.param(403, "UNKNOWN", "provider_playback_refused", id="refused"),
        ],
    )
    async def test__not_played(
        self,
        spotify_status: int,
        reason: str,
        expected_code: str,
        spotify_wiremock: WireMockContext,
        url: str,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="PUT",
            url_path="/me/player/play",
            status=spotify_status,
            json_body={"error": {"status": spotify_status, "message": "Player command failed", "reason": reason}},
        )
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)

        response = await async_client.post(
            url, params={"provider": "spotify"}, json={"track_id": str(user_track_db.id)}
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["code"] == expected_code

    async def test__other_user__not_found(
        self,
        url: str,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        other_db = await UserTrackModelFactory.create_async()

        response = await async_client.post(url, params={"provider": "spotify"}, json={"track_id": str(other_db.id)})

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["code"] == "track_not_found"

    async def test__provider_not_connected(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)

        response = await async_client.post(
            url, params={"provider": "spotify"}, json={"track_id": str(user_track_db.id)}
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["code"] == "provider_not_connected"


class TestPlaybackPause:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("playback_pause")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.post(url, params={"provider": "spotify"})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    # Spotify's answer to a pause is a 200 whose body is no JSON
    @pytest.mark.wiremock("spotify")
    @pytest.mark.usefixtures("spotify_settings_wiremock")
    async def test__nominal(
        self,
        url: str,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, params={"provider": "spotify"})

        assert response.status_code == status.HTTP_204_NO_CONTENT


class TestPlaybackDuration:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("playback_duration_get")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url, params={"provider": "spotify", "id": "7J5pB49l9ycy9ImB6D9hu0"})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.wiremock("spotify")
    @pytest.mark.usefixtures("spotify_settings_wiremock", "spotify_app_token_stub")
    async def test__nominal(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url, params={"provider": "spotify", "id": "7J5pB49l9ycy9ImB6D9hu0"})

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"duration_ms": 359_400}

    @pytest.mark.wiremock("spotify")
    @pytest.mark.usefixtures("spotify_settings_wiremock", "spotify_app_token_stub")
    async def test__unknown_track(
        self,
        spotify_wiremock: WireMockContext,
        url: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        spotify_wiremock.create_mapping(method="GET", url_path="/tracks/unknown", status=404, json_body={})

        response = await async_client.get(url, params={"provider": "spotify", "id": "unknown"})

        assert response.status_code == status.HTTP_502_BAD_GATEWAY
        assert response.json()["code"] == "provider_failed"

    async def test__id__invalid(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        # A slash would turn the ID into another path of the provider
        response = await async_client.get(url, params={"provider": "spotify", "id": "abc/def"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
