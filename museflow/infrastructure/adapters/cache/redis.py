import json
import logging
import uuid
from dataclasses import asdict
from datetime import timedelta
from typing import Final

from pydantic import TypeAdapter

from redis.asyncio import Redis
from redis.exceptions import RedisError

from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.cache import JobProgressCachePort
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import CacheUnavailableError
from museflow.domain.value_objects.job import JobProgress
from museflow.domain.value_objects.track import AlbumCover

logger = logging.getLogger(__name__)


class RedisAlbumCoverCache(AlbumCoverCachePort):
    """One key per track, `<prefix>:<provider>:<provider ID>`, holding its cover as JSON, `null` for none."""

    def __init__(self, client: Redis, key_prefix: str, ttl: timedelta) -> None:
        self._client = client
        self._key_prefix = key_prefix
        self._ttl = ttl

    async def get_many(self, provider: MusicProvider, provider_ids: list[str]) -> dict[str, AlbumCover | None]:
        try:
            values = await self._client.mget([self._key(provider, provider_id) for provider_id in provider_ids])
        except RedisError as e:
            raise CacheUnavailableError("The album cover cache cannot be read") from e

        covers: dict[str, AlbumCover | None] = {}
        for provider_id, value in zip(provider_ids, values, strict=True):
            if value is None:
                continue

            # An entry that no longer decodes (an older shape, a hand edit) is a miss: the provider is asked again
            try:
                cover = json.loads(value)
                covers[provider_id] = AlbumCover(**cover) if cover is not None else None
            except ValueError, TypeError:
                logger.warning(f"Album cover cache entry of {provider} {provider_id} unreadable, read as a miss")

        return covers

    async def set_many(self, provider: MusicProvider, covers: dict[str, AlbumCover | None]) -> None:
        async with self._client.pipeline(transaction=False) as pipeline:
            for provider_id, cover in covers.items():
                value = json.dumps(asdict(cover) if cover else None)
                pipeline.set(self._key(provider, provider_id), value, ex=self._ttl)

            try:
                await pipeline.execute()
            except RedisError as e:
                raise CacheUnavailableError("The album cover cache cannot be written") from e

    def _key(self, provider: MusicProvider, provider_id: str) -> str:
        return f"{self._key_prefix}:{provider}:{provider_id}"


class RedisJobProgressCache(JobProgressCachePort):
    """One key per job, `<prefix>:<job ID>`, holding its progress as JSON."""

    _ProgressAdapter: Final[TypeAdapter[JobProgress]] = TypeAdapter(JobProgress)

    def __init__(self, client: Redis, key_prefix: str, ttl: timedelta) -> None:
        self._client = client
        self._key_prefix = key_prefix
        self._ttl = ttl

    async def get_many(self, job_ids: list[uuid.UUID]) -> dict[uuid.UUID, JobProgress]:
        try:
            values = await self._client.mget([self._key(job_id) for job_id in job_ids])
        except RedisError as e:
            raise CacheUnavailableError("The job progress cache cannot be read") from e

        progress: dict[uuid.UUID, JobProgress] = {}
        for job_id, value in zip(job_ids, values, strict=True):
            if value is None:
                continue

            # A worker of another version may write a step this one does not know
            try:
                progress[job_id] = self._ProgressAdapter.validate_json(value)
            except ValueError:
                logger.warning(f"Progress of job {job_id} unreadable, left out")

        return progress

    async def set(self, job_id: uuid.UUID, progress: JobProgress) -> None:
        try:
            await self._client.set(self._key(job_id), self._ProgressAdapter.dump_json(progress), ex=self._ttl)
        except RedisError as e:
            raise CacheUnavailableError("The job progress cache cannot be written") from e

    async def delete(self, job_id: uuid.UUID) -> None:
        try:
            await self._client.delete(self._key(job_id))
        except RedisError as e:
            raise CacheUnavailableError("The job progress cache cannot be written") from e

    def _key(self, job_id: uuid.UUID) -> str:
        return f"{self._key_prefix}:{job_id}"
