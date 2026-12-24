import json
import logging
from typing import Any
from typing import cast

import pytest

from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import Track
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.exceptions import ProviderPageValidationError
from museflow.domain.exceptions import ProviderPlaybackRefusedError
from museflow.domain.exceptions import ProviderSearchQueryInvalidError
from museflow.domain.value_objects.track import AlbumCover
from museflow.infrastructure.adapters.providers.spotify.library import SpotifyLibraryAdapter

from tests import ASSETS_DIR
from tests.integration.utils.wiremock import WireMockContext
from tests.unit.factories.entities.track import TrackFactory

EMPTY_SEARCH_PAGE = {
    "tracks": {"href": "", "limit": 10, "next": None, "offset": 0, "previous": None, "total": 0, "items": []}
}


@pytest.mark.wiremock("spotify")
class TestSpotifyLibrary:
    @pytest.fixture
    def search_page(self) -> dict[str, Any]:
        """The first page of the search stub, for a test to change before it serves its own."""
        filepath = ASSETS_DIR / "wiremock" / "spotify" / "__files" / "search_track_page_1.json"
        return cast(dict[str, Any], json.loads(filepath.read_text()))

    @pytest.fixture
    def playlist_tracks(self) -> list[Track]:
        return [
            TrackFactory.build(provider_links=[ProviderLink(provider=MusicProvider.SPOTIFY, provider_id=track_id)])
            for track_id in ["7J5pB49l9ycy9ImB6D9hu0", "1Fp4njyRHJYyMTKP899c0q", "7eOSOc9z6gcsGBznsg5mk3"]
        ]

    async def test__search_artist_tracks__page_validation_error(
        self,
        spotify_library: SpotifyLibraryAdapter,
        spotify_wiremock: WireMockContext,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/search",
            status=200,
            json_body={"no_tracks_key": "unexpected"},
        )

        with pytest.raises(ProviderPageValidationError):
            await spotify_library.search_artist_tracks(artist="Grupo Niche", max_pages=1)

    async def test__search_artist_tracks__query_invalid(
        self,
        spotify_library: SpotifyLibraryAdapter,
        spotify_wiremock: WireMockContext,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/search",
            status=400,
            json_body={"error": {"status": 400, "message": "Bad request."}},
        )

        with pytest.raises(ProviderSearchQueryInvalidError, match="Spotify rejected the search query for artist"):
            await spotify_library.search_artist_tracks(artist="Caf\x00\x19", max_pages=1)

    async def test__search_artist_tracks__nominal(
        self,
        spotify_library: SpotifyLibraryAdapter,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A short first page does not end the search: the pages are read up to `max_pages`."""
        with caplog.at_level(logging.DEBUG):
            found = await spotify_library.search_artist_tracks(artist="Grupo Niche", max_pages=2)

        # 5 tracks on the first page of 10, then 3 more on the next one.
        assert len(found.tracks) == 8
        assert [message for message in caplog.messages if message.startswith("Search query")] == [
            "Search query 'artist:\"Grupo Niche\"' returned 8 track(s)",
        ]
        assert [(track.name, track.album_name, track.album_year) for track in found.tracks[:2]] == [
            ("Mi Pueblo", "The Best", 1988),
            ("Mi Pueblo", "Llegando Al 100%", 1992),
        ]
        # The album images of each answer, one cover per track
        assert list(found.covers) == [track.get_provider_id(MusicProvider.SPOTIFY) for track in found.tracks]
        assert found.covers["30xocklvViCtxktihAEZM8"] == AlbumCover(
            small="https://i.scdn.co/image/ab67616d00001e0251c9409f7962e3aee55c74c6",
            large="https://i.scdn.co/image/ab67616d0000b27351c9409f7962e3aee55c74c6",
        )

    async def test__search_artist_tracks__long_name(
        self,
        search_page: dict[str, Any],
        spotify_library: SpotifyLibraryAdapter,
        spotify_wiremock: WireMockContext,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A name at the maximum is kept; a primary artist beyond leaves its track out, not the page; a featuring or
        an album beyond leaves out only itself."""
        items = search_page["tracks"]["items"]
        items[0]["name"] = "a" * 512
        items[1]["artists"][0]["name"] = "a" * 513
        items[2]["artists"].append({"name": "a" * 513})
        items[2]["album"]["name"] = "a" * 513
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/search",
            status=200,
            json_body=search_page,
            priority=0,
        )

        with caplog.at_level(logging.WARNING):
            found = await spotify_library.search_artist_tracks(artist="Grupo Niche", max_pages=1)

        assert found.tracks[0].name == "a" * 512
        assert items[1]["id"] not in [track.get_provider_id(MusicProvider.SPOTIFY) for track in found.tracks]
        assert items[1]["id"] not in found.covers
        assert f"Spotify track {items[1]['id']} skipped: a name over 512 characters" in caplog.messages
        kept = next(track for track in found.tracks if track.get_provider_id(MusicProvider.SPOTIFY) == items[2]["id"])
        assert kept.artists == [artist["name"] for artist in items[2]["artists"][:-1]]
        assert kept.album_name is None

    async def test__search_artist_tracks__image_invalid(
        self,
        search_page: dict[str, Any],
        spotify_library: SpotifyLibraryAdapter,
        spotify_wiremock: WireMockContext,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A malformed album image is left out, not its track nor the page: the cover comes from the others."""
        items = search_page["tracks"]["items"]
        items[0]["album"]["images"][0]["url"] = "http://img.example.com/640.jpg"
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/search",
            status=200,
            json_body=search_page,
            priority=0,
        )

        with caplog.at_level(logging.WARNING):
            found = await spotify_library.search_artist_tracks(artist="Grupo Niche", max_pages=1)

        assert len(found.tracks) == 5
        assert found.covers[items[0]["id"]] == AlbumCover(
            small=items[0]["album"]["images"][1]["url"],
            large=items[0]["album"]["images"][1]["url"],
        )
        assert "Spotify album: 1 malformed image(s) left out" in caplog.messages

    async def test__search_artist_tracks__empty_page__stops(
        self,
        spotify_library: SpotifyLibraryAdapter,
        spotify_wiremock: WireMockContext,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/search",
            status=200,
            query_params={"q": 'artist:"Grupo Niche"', "offset": 20},
            json_body=EMPTY_SEARCH_PAGE,
        )

        found = await spotify_library.search_artist_tracks(artist="Grupo Niche", max_pages=10)

        assert len(found.tracks) == 8

    async def test__search_artist_catalogue__nominal(
        self,
        search_page: dict[str, Any],
        spotify_library: SpotifyLibraryAdapter,
        spotify_wiremock: WireMockContext,
    ) -> None:
        """One search per release year range, newest first: here only two ranges hold tracks."""
        items = search_page["tracks"]["items"]

        def page(tracks: list[dict[str, Any]]) -> dict[str, Any]:
            return {"tracks": {**search_page["tracks"], "items": tracks, "total": len(tracks)}}

        spotify_wiremock.create_mapping(method="GET", url_path="/search", status=200, json_body=EMPTY_SEARCH_PAGE)

        for years, tracks in [("1980-1989", items[:1]), ("2005-2009", items[2:4])]:
            spotify_wiremock.create_mapping(
                method="GET",
                url_path="/search",
                status=200,
                query_params={"q": f'artist:"Grupo Niche" year:{years}'},
                json_body=page(tracks),
                priority=0,
            )

        found = await spotify_library.search_artist_catalogue(artist="Grupo Niche", max_pages=1)

        assert [(track.name, track.album_year) for track in found.tracks] == [
            ("Mi Pueblo Natal", 2005),
            ("Mi Pueblo", 2007),
            ("Mi Pueblo", 1988),
        ]
        # The covers of every year range
        assert set(found.covers) == {items[0]["id"], items[2]["id"], items[3]["id"]}

    async def test__search_artist_catalogue__query_invalid(
        self,
        spotify_library: SpotifyLibraryAdapter,
        spotify_wiremock: WireMockContext,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/search",
            status=400,
            json_body={"error": {"status": 400, "message": "Bad request."}},
        )

        with pytest.raises(ProviderSearchQueryInvalidError, match="Spotify rejected the search query for artist"):
            await spotify_library.search_artist_catalogue(artist="Caf\x00\x19", max_pages=1)

    @pytest.mark.parametrize("position_ms", [0, 42_000])
    async def test__play_track__nominal(self, spotify_library: SpotifyLibraryAdapter, position_ms: int) -> None:
        # WireMock answers these two positions of this track only, and the seek to the second one
        await spotify_library.play_track("6rqhFgbbKwnb9MLmUQDhG6", position_ms=position_ms)

    async def test__play_track__seek_refused(
        self,
        spotify_library: SpotifyLibraryAdapter,
        spotify_wiremock: WireMockContext,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="PUT",
            url_path="/me/player/seek",
            status=403,
            json_body={"error": {"status": 403, "message": "Player command failed", "reason": "UNKNOWN"}},
        )

        with pytest.raises(ProviderPlaybackRefusedError):
            await spotify_library.play_track("6rqhFgbbKwnb9MLmUQDhG6", position_ms=42_000)

    async def test__create_playlist__nominal(
        self,
        playlist_tracks: list[Track],
        spotify_library: SpotifyLibraryAdapter,
    ) -> None:
        playlist = await spotify_library.create_playlist(
            title="Friday night",
            type=PlaylistType.DISCOVERY,
            tracks=playlist_tracks,
        )

        assert playlist.id is not None
        assert playlist.user_id == spotify_library.user.id
        assert playlist.title == "Friday night"
        assert playlist.provider == MusicProvider.SPOTIFY
        assert playlist.provider_id == "5ta70oLZcXLReU7bEEXQXy"
        assert playlist.snapshot_id == "AAAAAsNYTkn8k2rpWWck/VOdy+GiqV1c"
        assert playlist.tracks == []
        assert playlist.type == PlaylistType.DISCOVERY
