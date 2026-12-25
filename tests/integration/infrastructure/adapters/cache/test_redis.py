import logging
import uuid
from datetime import timedelta

import pytest
from redis.asyncio import Redis

from museflow.domain.enums import MusicProvider
from museflow.domain.enums import ProgressStep
from museflow.domain.exceptions import CacheUnavailableError
from museflow.domain.value_objects.job import JobProgress
from museflow.domain.value_objects.track import AlbumCover
from museflow.infrastructure.adapters.cache.redis import RedisAlbumCoverCache
from museflow.infrastructure.adapters.cache.redis import RedisJobProgressCache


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


class TestRedisJobProgressCache:
    @pytest.fixture
    def cache(self, redis_client: Redis, redis_key_prefix: str) -> RedisJobProgressCache:
        return RedisJobProgressCache(
            redis_client, key_prefix=f"{redis_key_prefix}:job_progress", ttl=timedelta(hours=1)
        )

    @pytest.fixture
    def unavailable_cache(self, unavailable_redis_client: Redis) -> RedisJobProgressCache:
        return RedisJobProgressCache(unavailable_redis_client, key_prefix="job_progress", ttl=timedelta(hours=1))

    async def test__set__get_many__nominal(
        self,
        cache: RedisJobProgressCache,
        redis_client: Redis,
        redis_key_prefix: str,
    ) -> None:
        job_id, other_job_id, silent_job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        progress = JobProgress(step=ProgressStep.HISTORY_SAVE, done=200, total=400)
        other_progress = JobProgress(step=ProgressStep.DISCOVERY_PICKS, attempt=2)

        await cache.set(job_id, JobProgress(step=ProgressStep.HISTORY_READ))
        await cache.set(job_id, progress)
        await cache.set(other_job_id, other_progress)

        assert await cache.get_many([job_id, silent_job_id, other_job_id]) == {
            job_id: progress,
            other_job_id: other_progress,
        }
        ttl = await redis_client.ttl(f"{redis_key_prefix}:job_progress:{job_id}")
        assert timedelta(minutes=59) < timedelta(seconds=ttl) <= timedelta(hours=1)

    async def test__delete__nominal(self, cache: RedisJobProgressCache) -> None:
        job_id = uuid.uuid4()
        await cache.set(job_id, JobProgress(step=ProgressStep.HISTORY_READ))

        await cache.delete(job_id)

        assert await cache.get_many([job_id]) == {}

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("not json", id="not_json"),
            pytest.param('{"step": "a_step_of_another_version"}', id="unknown_step"),
        ],
    )
    async def test__get_many__unreadable(
        self,
        cache: RedisJobProgressCache,
        redis_client: Redis,
        redis_key_prefix: str,
        value: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        job_id = uuid.uuid4()
        await redis_client.set(f"{redis_key_prefix}:job_progress:{job_id}", value)

        with caplog.at_level(logging.WARNING):
            progress = await cache.get_many([job_id])

        assert progress == {}
        assert f"Progress of job {job_id} unreadable, left out" in caplog.text

    async def test__get_many__unavailable(self, unavailable_cache: RedisJobProgressCache) -> None:
        with pytest.raises(CacheUnavailableError, match="cannot be read"):
            await unavailable_cache.get_many([uuid.uuid4()])

    async def test__set__unavailable(self, unavailable_cache: RedisJobProgressCache) -> None:
        with pytest.raises(CacheUnavailableError, match="cannot be written"):
            await unavailable_cache.set(uuid.uuid4(), JobProgress(step=ProgressStep.HISTORY_READ))

    async def test__delete__unavailable(self, unavailable_cache: RedisJobProgressCache) -> None:
        with pytest.raises(CacheUnavailableError, match="cannot be written"):
            await unavailable_cache.delete(uuid.uuid4())
