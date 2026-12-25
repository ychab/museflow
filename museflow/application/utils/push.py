import re
from collections.abc import Sequence
from typing import Final
from urllib.parse import urlsplit

# Printable ASCII but the backslash: two URL parsers may read any other character differently, one here and another
# when the request is sent, and so find two hosts in one URL
_ENDPOINT_PATTERN: Final[re.Pattern[str]] = re.compile(r"[!-\[\]-~]+")
_HOST_PATTERN: Final[re.Pattern[str]] = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*")

_DEFAULT_PORTS: Final[dict[str, int]] = {"http": 80, "https": 443}


def is_push_endpoint_allowed(endpoint: str, allowed_origins: Sequence[str]) -> bool:
    """Whether the server may call a push endpoint, an address its user gives: else they would have it call any host,
    those of its own network included (SSRF).

    Checked on the parsed URL, never with a pattern on the raw text, which a user info or a fragment can fool.

    Args:
        allowed_origins: As `https://push.example.com`, without a default port. A host starting with `*.` allows every
            subdomain, at any depth, not the domain itself.
    """
    if not _ENDPOINT_PATTERN.fullmatch(endpoint) or "#" in endpoint:
        return False

    try:
        url = urlsplit(endpoint)
        host, port = url.hostname or "", url.port
    except ValueError:
        return False

    if url.username is not None or not _HOST_PATTERN.fullmatch(host):
        return False

    if port is not None and port != _DEFAULT_PORTS.get(url.scheme):
        host = f"{host}:{port}"

    for origin in allowed_origins:
        allowed_scheme, _, allowed_host = origin.partition("://")
        if url.scheme != allowed_scheme:
            continue
        if host == allowed_host or (allowed_host.startswith("*.") and host.endswith(allowed_host[1:])):
            return True

    return False
