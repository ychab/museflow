import logging
from typing import Final

import pytest

from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.value_objects.track import AlbumCover
from museflow.infrastructure.adapters.providers.spotify.catalog import SpotifyCatalogAdapter
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.adapters.providers.spotify.token import SpotifyAppToken

from tests.integration.utils.wiremock import WireMockContext

# The tracks of the static stub, which answers them whatever the IDs asked
_IDS: Final[list[str]] = ["7J5pB49l9ycy9ImB6D9hu0", "4BqYFb5LHhRmmTDsPyUmQg"]


@pytest.mark.wiremock("spotify")
class TestSpotifyCatalogAdapter:
    @pytest.fixture
    def app_token_given_once(self, spotify_wiremock: WireMockContext) -> None:
        """Spotify gives the application one token, then refuses any other."""
        spotify_wiremock.create_mapping(
            method="POST",
            url_path="/api/token",
            status=200,
            json_body={"token_type": "Bearer", "access_token": "dummy-app-token", "expires_in": 3600},
            scenario_name="app_token_given_once",
            required_state="Started",
            new_state="Given",
        )
        spotify_wiremock.create_mapping(
            method="POST",
            url_path="/api/token",
            status=400,
            json_body={},
            scenario_name="app_token_given_once",
            required_state="Given",
        )

    async def test__get_album_covers__nominal(self, spotify_catalog: SpotifyCatalogAdapter) -> None:
        covers = await spotify_catalog.get_album_covers(["7J5pB49l9ycy9ImB6D9hu0", "4BqYFb5LHhRmmTDsPyUmQg"])

        assert covers == {
            "7J5pB49l9ycy9ImB6D9hu0": AlbumCover(
                small="https://i.scdn.co/image/ab67616d00001e02f715e5026571c08ed4357b1f",
                large="https://i.scdn.co/image/ab67616d0000b273f715e5026571c08ed4357b1f",
            ),
            "4BqYFb5LHhRmmTDsPyUmQg": AlbumCover(
                small="https://i.scdn.co/image/ab67616d00001e0252ba3103015d3dad0f4b748d",
                large="https://i.scdn.co/image/ab67616d0000b27352ba3103015d3dad0f4b748d",
            ),
        }

    async def test__get_album_covers__unknown_and_relinked(
        self,
        spotify_wiremock: WireMockContext,
        spotify_catalog: SpotifyCatalogAdapter,
    ) -> None:
        relinked = {
            "id": "other",
            "album": {"name": "Demo", "images": [{"url": "https://img.example.com/640.jpg", "width": 640}]},
        }
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/tracks",
            query_params={"ids": "unknown,asked"},
            status=200,
            json_body={"tracks": [None, relinked]},
        )

        covers = await spotify_catalog.get_album_covers(["unknown", "asked"])

        cover = AlbumCover(small="https://img.example.com/640.jpg", large="https://img.example.com/640.jpg")
        assert covers == {"unknown": None, "asked": cover}

    async def test__get_album_covers__token_revoked(
        self,
        spotify_wiremock: WireMockContext,
        spotify_catalog: SpotifyCatalogAdapter,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/tracks",
            status=401,
            scenario_name="app_token_revoked",
            required_state="Started",
            new_state="New token",
        )
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/tracks",
            status=200,
            json_body={"tracks": [{"id": "abc", "album": {"name": "Demo", "images": []}}]},
            scenario_name="app_token_revoked",
            required_state="New token",
        )

        covers = await spotify_catalog.get_album_covers(["abc"])

        assert covers == {"abc": None}

    async def test__get_album_covers__token_refused(
        self,
        spotify_wiremock: WireMockContext,
        spotify_catalog: SpotifyCatalogAdapter,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        spotify_wiremock.create_mapping(method="POST", url_path="/api/token", status=400, json_body={})

        with caplog.at_level(logging.ERROR), pytest.raises(ProviderRequestError, match="Spotify album covers failed"):
            await spotify_catalog.get_album_covers(["abc"])

        assert "Spotify app token request failed: HTTP 400" in caplog.text

    async def test__get_album_covers__server_error(
        self,
        spotify_wiremock: WireMockContext,
        spotify_catalog: SpotifyCatalogAdapter,
    ) -> None:
        spotify_wiremock.create_mapping(method="GET", url_path="/tracks", status=500, json_body={})

        with pytest.raises(ProviderRequestError, match="Spotify album covers failed"):
            await spotify_catalog.get_album_covers(["abc"])

    async def test__get_album_covers__rate_limited(
        self,
        spotify_wiremock: WireMockContext,
        spotify_catalog: SpotifyCatalogAdapter,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="GET", url_path="/tracks", status=429, json_body={}, headers={"Retry-After": "1"}
        )

        with pytest.raises(ProviderRateLimitExceededError):
            await spotify_catalog.get_album_covers(["abc"])

    @pytest.mark.parametrize(
        "json_body",
        [
            pytest.param({"tracks": "none"}, id="not_a_list"),
            pytest.param({"tracks": []}, id="another_length"),
        ],
    )
    async def test__get_album_covers__unexpected_shape(
        self,
        spotify_wiremock: WireMockContext,
        spotify_catalog: SpotifyCatalogAdapter,
        caplog: pytest.LogCaptureFixture,
        json_body: dict[str, object],
    ) -> None:
        spotify_wiremock.create_mapping(method="GET", url_path="/tracks", status=200, json_body=json_body)

        with caplog.at_level(logging.ERROR), pytest.raises(ProviderRequestError, match="unexpected shape"):
            await spotify_catalog.get_album_covers(["abc"])

        assert "Spotify album covers in an unexpected shape" in caplog.text

    async def test__get_album_covers__image_invalid(
        self,
        spotify_wiremock: WireMockContext,
        spotify_catalog: SpotifyCatalogAdapter,
    ) -> None:
        """An image the clients may not load is left out: a track with no other image has no cover."""
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/tracks",
            status=200,
            json_body={"tracks": [{"album": {"name": "Demo", "images": [{"url": "http://img.example.com/640.jpg"}]}}]},
        )

        covers = await spotify_catalog.get_album_covers(["abc"])

        assert covers == {"abc": None}

    @pytest.mark.usefixtures("app_token_given_once")
    async def test__get_album_covers__app_token_reused(self, spotify_catalog: SpotifyCatalogAdapter) -> None:
        await spotify_catalog.get_album_covers(_IDS)

        covers = await spotify_catalog.get_album_covers(_IDS)

        assert list(covers) == _IDS

    @pytest.mark.usefixtures("spotify_app_token_stub")
    async def test__get_album_covers__timeout(
        self,
        spotify_wiremock: WireMockContext,
        spotify_oauth: SpotifyOAuthAdapter,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        spotify_wiremock.create_mapping(method="GET", url_path="/tracks", status=200, json_body={}, delay_ms=1_000)
        catalog = SpotifyCatalogAdapter(spotify_oauth, app_token=SpotifyAppToken(buffer_seconds=300), timeout=0.1)

        with caplog.at_level(logging.WARNING), pytest.raises(ProviderRequestError, match="timed out"):
            await catalog.get_album_covers(["abc"])

        assert "Spotify album covers took more than 0.1s, 1 asked" in caplog.text

    async def test__get_track_duration_ms__nominal(self, spotify_catalog: SpotifyCatalogAdapter) -> None:
        duration_ms = await spotify_catalog.get_track_duration_ms("7J5pB49l9ycy9ImB6D9hu0")

        assert duration_ms == 359_400

    async def test__get_track_duration_ms__unexpected_shape(
        self,
        spotify_wiremock: WireMockContext,
        spotify_catalog: SpotifyCatalogAdapter,
    ) -> None:
        spotify_wiremock.create_mapping(method="GET", url_path="/tracks/abc", status=200, json_body={})

        with pytest.raises(ProviderRequestError, match="Spotify track duration in an unexpected shape"):
            await spotify_catalog.get_track_duration_ms("abc")
