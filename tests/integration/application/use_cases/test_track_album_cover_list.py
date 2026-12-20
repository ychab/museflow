import logging
from datetime import timedelta

import pytest
from redis.asyncio import Redis

from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.use_cases.track_album_cover_list import get_album_covers
from museflow.domain.enums import MusicProvider
from museflow.domain.value_objects.track import AlbumCover
from museflow.infrastructure.adapters.cache.redis import RedisAlbumCoverCache
from museflow.infrastructure.adapters.providers.spotify.catalog import SpotifyCatalogAdapter

from tests.integration.utils.wiremock import WireMockContext


@pytest.mark.wiremock("spotify")
class TestGetAlbumCovers:
    async def test__nominal(
        self,
        spotify_wiremock: WireMockContext,
        album_cover_cache: AlbumCoverCachePort,
        spotify_catalog: SpotifyCatalogAdapter,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/tracks",
            query_params={"ids": "7J5pB49l9ycy9ImB6D9hu0"},
            status=200,
            json_body={
                "tracks": [
                    {
                        "id": "7J5pB49l9ycy9ImB6D9hu0",
                        "album": {
                            "name": "Demo",
                            "images": [
                                {"url": "https://img.example.com/640.jpg", "width": 640},
                                {"url": "https://img.example.com/300.jpg", "width": 300},
                            ],
                        },
                    }
                ]
            },
        )

        cached = AlbumCover(
            small="https://img.example.com/cached-300.jpg", large="https://img.example.com/cached-640.jpg"
        )
        await album_cover_cache.set_many(MusicProvider.SPOTIFY, {"4BqYFb5LHhRmmTDsPyUmQg": cached})

        covers = await get_album_covers(
            provider=MusicProvider.SPOTIFY,
            provider_ids=["7J5pB49l9ycy9ImB6D9hu0", "4BqYFb5LHhRmmTDsPyUmQg", "7J5pB49l9ycy9ImB6D9hu0"],
            cache=album_cover_cache,
            catalog=spotify_catalog,
        )

        fetched = AlbumCover(small="https://img.example.com/300.jpg", large="https://img.example.com/640.jpg")
        # The cached cover is served as kept, not asked again
        assert covers == {"4BqYFb5LHhRmmTDsPyUmQg": cached, "7J5pB49l9ycy9ImB6D9hu0": fetched}
        kept = await album_cover_cache.get_many(MusicProvider.SPOTIFY, ["7J5pB49l9ycy9ImB6D9hu0"])
        assert kept == {"7J5pB49l9ycy9ImB6D9hu0": fetched}

    async def test__cache__unavailable(
        self,
        unavailable_redis_client: Redis,
        spotify_catalog: SpotifyCatalogAdapter,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        cache = RedisAlbumCoverCache(unavailable_redis_client, key_prefix="album_cover", ttl=timedelta(hours=24))

        with caplog.at_level(logging.WARNING):
            covers = await get_album_covers(
                provider=MusicProvider.SPOTIFY,
                provider_ids=["7J5pB49l9ycy9ImB6D9hu0", "4BqYFb5LHhRmmTDsPyUmQg"],
                cache=cache,
                catalog=spotify_catalog,
            )

        # The static stub gives both covers: the provider still answers without the cache
        assert list(covers) == ["7J5pB49l9ycy9ImB6D9hu0", "4BqYFb5LHhRmmTDsPyUmQg"]
        assert "Album cover cache unavailable, asking spotify for every cover" in caplog.text
        assert "Album cover cache unavailable, 2 covers not kept" in caplog.text
