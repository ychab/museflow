import logging
from unittest import mock

import pytest

from museflow.application.ports.providers.catalog import ProviderCatalogPort
from museflow.application.use_cases.track_album_cover_list import get_album_covers
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.value_objects.track import AlbumCover


class TestGetAlbumCovers:
    @pytest.fixture
    def mock_catalog(self) -> mock.AsyncMock:
        return mock.AsyncMock(spec=ProviderCatalogPort)

    @pytest.fixture
    def cover(self) -> AlbumCover:
        return AlbumCover(small="https://img.example.com/300.jpg", large="https://img.example.com/640.jpg")

    async def test__all_cached(
        self,
        mock_album_cover_cache: mock.AsyncMock,
        mock_catalog: mock.AsyncMock,
        cover: AlbumCover,
    ) -> None:
        mock_album_cover_cache.get_many.return_value = {"abc": cover}

        covers = await get_album_covers(
            MusicProvider.SPOTIFY, ["abc"], cache=mock_album_cover_cache, catalog=mock_catalog
        )

        assert covers == {"abc": cover}
        mock_catalog.get_album_covers.assert_not_awaited()

    async def test__catalog__error(
        self,
        mock_album_cover_cache: mock.AsyncMock,
        mock_catalog: mock.AsyncMock,
        cover: AlbumCover,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_album_cover_cache.get_many.return_value = {"abc": cover}
        mock_catalog.get_album_covers.side_effect = ProviderRequestError("down")

        with caplog.at_level(logging.WARNING):
            covers = await get_album_covers(
                MusicProvider.SPOTIFY, ["abc", "def"], cache=mock_album_cover_cache, catalog=mock_catalog
            )

        assert covers == {"abc": cover}
        mock_album_cover_cache.set_many.assert_not_awaited()
        assert "spotify gave no album covers, 1 left out" in caplog.text

    async def test__catalog__nothing_found(
        self, mock_album_cover_cache: mock.AsyncMock, mock_catalog: mock.AsyncMock
    ) -> None:
        mock_album_cover_cache.get_many.return_value = {}
        mock_catalog.get_album_covers.return_value = {}

        covers = await get_album_covers(
            MusicProvider.SPOTIFY, ["unknown"], cache=mock_album_cover_cache, catalog=mock_catalog
        )

        assert covers == {}
        mock_album_cover_cache.set_many.assert_not_awaited()
