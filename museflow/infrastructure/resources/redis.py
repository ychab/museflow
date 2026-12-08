from redis.asyncio import Redis

from museflow.infrastructure.config.settings.redis import redis_settings


def create_redis_client_from_settings() -> Redis:
    """Builds the Redis client of a process: it connects on its first command, and is closed (`aclose`) on shutdown.

    Raises:
        RuntimeError: If the Redis settings are missing.
    """
    if redis_settings.URL is None:
        raise RuntimeError("Did you forget to export REDIS_ env vars?")

    return Redis.from_url(
        str(redis_settings.URL.get_secret_value()),
        socket_timeout=redis_settings.SOCKET_TIMEOUT_SECONDS,
        socket_connect_timeout=redis_settings.SOCKET_TIMEOUT_SECONDS,
    )
