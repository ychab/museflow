from typing import Final

import pytest

from museflow.domain.value_objects.track import AlbumCover
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_album_cover
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_token_payload
from museflow.infrastructure.adapters.providers.spotify.mappers import to_domain_track
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyAlbum
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyToken
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyTrack

_URL_100: Final[str] = "https://img.example.com/100.jpg"
_URL_300: Final[str] = "https://img.example.com/300.jpg"


class TestToDomainTokenPayload:
    def test__missing_refresh_token(self) -> None:
        spotify_token = SpotifyToken(
            token_type="bearer",
            access_token="dummy-access-token",
            refresh_token=None,
            expires_in=15,
        )

        with pytest.raises(ValueError, match="Refresh token is missing from both response and existing state."):
            to_domain_token_payload(spotify_token)


class TestToDomainTrack:
    @pytest.mark.parametrize(
        ("album", "expected"),
        [
            pytest.param({"name": "An Album", "release_date": "1992-03-03"}, 1992, id="day"),
            pytest.param({"name": "An Album", "release_date": "1988"}, 1988, id="year"),
            pytest.param({"name": "An Album", "release_date": "0000"}, None, id="unknown"),
            pytest.param({"name": "An Album"}, None, id="missing"),
            pytest.param(None, None, id="no_album"),
        ],
    )
    def test__album_year(self, album: dict[str, str] | None, expected: int | None) -> None:
        spotify_track = SpotifyTrack.model_validate(
            {
                "id": "30xocklvViCtxktihAEZM8",
                "name": "A Song",
                "href": "https://api.spotify.com/v1/tracks/30xocklvViCtxktihAEZM8",
                "is_local": False,
                "artists": [{"name": "A Band"}],
                "album": album,
            }
        )

        assert to_domain_track(spotify_track).album_year == expected

    def test__artists__featuring_too_long__left_out(self) -> None:
        spotify_track = SpotifyTrack.model_validate(
            {
                "id": "30xocklvViCtxktihAEZM8",
                "name": "A Song",
                "href": "https://api.spotify.com/v1/tracks/30xocklvViCtxktihAEZM8",
                "is_local": False,
                "artists": [{"name": "A Band"}, {"name": "a" * 513}, {"name": "A Guest"}],
            }
        )

        track = to_domain_track(spotify_track)

        assert track.artists == ["A Band", "A Guest"]

    def test__album__too_long__left_out(self) -> None:
        spotify_track = SpotifyTrack.model_validate(
            {
                "id": "30xocklvViCtxktihAEZM8",
                "name": "A Song",
                "href": "https://api.spotify.com/v1/tracks/30xocklvViCtxktihAEZM8",
                "is_local": False,
                "artists": [{"name": "A Band"}],
                "album": {"name": "a" * 513},
            }
        )

        track = to_domain_track(spotify_track)

        assert track.album_name is None

    def test__artists__over_max__first_kept(self) -> None:
        spotify_track = SpotifyTrack.model_validate(
            {
                "id": "30xocklvViCtxktihAEZM8",
                "name": "A Song",
                "href": "https://api.spotify.com/v1/tracks/30xocklvViCtxktihAEZM8",
                "is_local": False,
                "artists": [{"name": f"Artist {i}"} for i in range(21)],
            }
        )

        track = to_domain_track(spotify_track)

        assert track.artists == [f"Artist {i}" for i in range(20)]


class TestToDomainAlbumCover:
    @pytest.mark.parametrize(
        ("images", "expected"),
        [
            pytest.param(
                [{"url": "https://img.example.com/64.jpg", "width": 64}, {"url": _URL_100, "width": 100}],
                AlbumCover(small=_URL_100, large=_URL_100),
                id="none_wide_enough",
            ),
            pytest.param(
                [{"url": "https://img.example.com/unknown.jpg", "width": None}, {"url": _URL_300, "width": 300}],
                AlbumCover(small=_URL_300, large=_URL_300),
                id="unknown_width_smallest",
            ),
        ],
    )
    def test__images(self, images: list[dict[str, str | int | None]], expected: AlbumCover) -> None:
        album = SpotifyAlbum.model_validate({"name": "Demo", "images": images})

        assert to_domain_album_cover(album) == expected

    def test__no_album(self) -> None:
        assert to_domain_album_cover(None) is None
