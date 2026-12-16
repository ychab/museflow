from datetime import timedelta
from typing import Final

from obstore.store import S3Store

from museflow.infrastructure.settings.s3 import s3_settings

# An upload is stored inside a request: the last try must end before the proxy gives up on the API, 60 seconds by
# default. No new try starts after the retry timeout.
_REQUEST_TIMEOUT: Final[timedelta] = timedelta(seconds=25)
_RETRY_TIMEOUT: Final[timedelta] = timedelta(seconds=30)
_MAX_RETRIES: Final[int] = 2


def create_s3_store_from_settings() -> S3Store:
    """Builds the client of the bucket for a process: it connects on its first call, and has nothing to close.

    Raises:
        RuntimeError: If an S3 setting is missing.
    """
    if (
        s3_settings.ENDPOINT is None
        or s3_settings.BUCKET is None
        or s3_settings.ACCESS_KEY_ID is None
        or s3_settings.SECRET_ACCESS_KEY is None
    ):
        raise RuntimeError(
            "MUSEFLOW_FILE_STORAGE=s3 needs S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY"
        )

    return S3Store(
        s3_settings.BUCKET,
        endpoint=str(s3_settings.ENDPOINT).rstrip("/"),
        region=s3_settings.REGION,
        access_key_id=s3_settings.ACCESS_KEY_ID,
        secret_access_key=s3_settings.SECRET_ACCESS_KEY.get_secret_value(),
        virtual_hosted_style_request=False,  # the bucket in the path: every service takes it, a local one only that
        # Plain HTTP, which the settings only accept on the machine itself
        client_options={"timeout": _REQUEST_TIMEOUT, "allow_http": s3_settings.ENDPOINT.scheme == "http"},
        retry_config={"max_retries": _MAX_RETRIES, "retry_timeout": _RETRY_TIMEOUT},
    )
