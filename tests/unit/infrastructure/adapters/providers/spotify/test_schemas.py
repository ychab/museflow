from datetime import datetime
from datetime import timedelta
from typing import Any

from pydantic import HttpUrl
from pydantic import ValidationError

import pytest

from museflow.domain.entities.user import User
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyAlbum
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyToken
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyTrack
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyTrackArtist
from museflow.infrastructure.adapters.providers.spotify.types import LocalUnsupported
from museflow.infrastructure.adapters.providers.spotify.types import SpotifyScope


class TestSpotifyScope:
    def test__required_scopes(self) -> None:
        assert SpotifyScope.required_scopes() == " ".join(
            [
                "playlist-modify-public",
                "playlist-modify-private",
                "user-modify-playback-state",
                "user-library-modify",
            ]
        )


class TestSpotifyTrack:
    def test__is_local__validation_error(self, user: User) -> None:
        with pytest.raises(ValidationError) as exc_info:
            SpotifyTrack(
                id="foo",
                name="Yé hô",
                href=HttpUrl("https://spotify.com/foo"),
                is_local=True,
                artists=[SpotifyTrackArtist(name="foo")],
            )

        assert exc_info.value.errors()[0]["type"] == LocalUnsupported
        assert "1 validation error for SpotifyTrack" in str(exc_info.value)
        assert "Unsupported local file" in str(exc_info.value)


class TestSpotifyAlbum:
    def test__images__not_a_list(self) -> None:
        """Only the images of a list are sorted out: another shape is refused."""
        with pytest.raises(ValidationError) as exc_info:
            SpotifyAlbum.model_validate({"name": "An Album", "images": "https://img.example.com/640.jpg"})

        assert [error["loc"] for error in exc_info.value.errors()] == [("images",)]


class TestSpotifyToken:
    def test__expires_in__invalid(self, frozen_time: datetime) -> None:
        payload: dict[str, Any] = {
            "token_type": "bearer",
            "access_token": "dummy-access-token",
            "refresh_token": "dummy-refresh-token",
            "expires_in": -15,
        }

        with pytest.raises(ValidationError) as exc_info:
            SpotifyToken(**payload)

        assert "1 validation error for SpotifyToken" in str(exc_info.value)
        assert "expires_in\n  Input should be greater than or equal to 0" in str(exc_info.value)

    @pytest.mark.parametrize(
        ("payload", "field"),
        [
            # A missing field makes the error show the whole response.
            (
                {"token_type": "bearer", "access_token": "dummy-access-token", "refresh_token": "dummy-refresh-token"},
                "expires_in",
            ),
            ({"token_type": "bearer", "access_token": ["dummy-access-token"], "expires_in": 3600}, "access_token"),
            (
                {
                    "token_type": "bearer",
                    "access_token": "dummy-access-token",
                    "refresh_token": ["dummy-refresh-token"],
                    "expires_in": 3600,
                },
                "refresh_token",
            ),
        ],
    )
    def test__validation_error__hides_tokens(self, payload: dict[str, Any], field: str) -> None:
        with pytest.raises(ValidationError) as exc_info:
            SpotifyToken(**payload)

        assert f"1 validation error for SpotifyToken\n{field}" in str(exc_info.value)
        assert "dummy-access-token" not in str(exc_info.value)
        assert "dummy-refresh-token" not in str(exc_info.value)

    def test__expires_at__nominal(self, frozen_time: datetime) -> None:
        expires_in = 3600
        spotify_token = SpotifyToken(
            **{
                "token_type": "bearer",
                "access_token": "dummy-access-token",
                "refresh_token": "dummy-refresh-token",
                "expires_in": expires_in,
            }
        )
        assert spotify_token.expires_at == frozen_time + timedelta(seconds=expires_in)
