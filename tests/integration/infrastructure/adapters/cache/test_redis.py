import logging
from datetime import timedelta

import pytest
from redis.asyncio import Redis

from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import CacheUnavailableError
from museflow.domain.value_objects.track import AlbumCover
from museflow.infrastructure.adapters.cache.redis import RedisAlbumCoverCache


class TestRedisAlbumCoverCache:
    @pytest.fixture
    def cache(self, redis_client: Redis, redis_key_prefix: str) -> RedisAlbumCoverCache:
        return RedisAlbumCoverCache(
            redis_client, key_prefix=f"{redis_key_prefix}:album_cover", ttl=timedelta(hours=24)
        )

    @pytest.fixture
    def unavailable_cache(self, unavailable_redis_client: Redis) -> RedisAlbumCoverCache:
        return RedisAlbumCoverCache(unavailable_redis_client, key_prefix="album_cover", ttl=timedelta(hours=24))

    async def test__nominal(self, cache: RedisAlbumCoverCache, redis_client: Redis, redis_key_prefix: str) -> None:
        cover = AlbumCover(small="https://img.example.com/300.jpg", large="https://img.example.com/640.jpg")

        await cache.set_many(MusicProvider.SPOTIFY, {"abc": cover, "nocover": None})
        covers = await cache.get_many(MusicProvider.SPOTIFY, ["abc", "nocover", "unknown"])

        assert covers == {"abc": cover, "nocover": None}
        ttl = await redis_client.ttl(f"{redis_key_prefix}:album_cover:spotify:abc")
        assert timedelta(hours=23) < timedelta(seconds=ttl) <= timedelta(hours=24)

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("not json", id="not_json"),
            pytest.param('"a text"', id="not_an_object"),
            pytest.param('{"small": "https://img.example.com/300.jpg"}', id="another_shape"),
        ],
    )
    async def test__get_many__unreadable(
        self,
        cache: RedisAlbumCoverCache,
        redis_client: Redis,
        redis_key_prefix: str,
        value: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        await redis_client.set(f"{redis_key_prefix}:album_cover:spotify:abc", value)

        with caplog.at_level(logging.WARNING):
            covers = await cache.get_many(MusicProvider.SPOTIFY, ["abc"])

        assert covers == {}
        assert "Album cover cache entry of spotify abc unreadable, read as a miss" in caplog.text

    async def test__get_many__unavailable(self, unavailable_cache: RedisAlbumCoverCache) -> None:
        with pytest.raises(CacheUnavailableError, match="cannot be read"):
            await unavailable_cache.get_many(MusicProvider.SPOTIFY, ["abc"])

    async def test__set_many__unavailable(self, unavailable_cache: RedisAlbumCoverCache) -> None:
        with pytest.raises(CacheUnavailableError, match="cannot be written"):
            await unavailable_cache.set_many(MusicProvider.SPOTIFY, {"abc": None})
