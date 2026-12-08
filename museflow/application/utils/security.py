import uuid
from typing import Final

# Neither in a UUID nor in a URL-safe secret: the first one splits the token
_REFRESH_TOKEN_SEPARATOR: Final[str] = "."


def format_refresh_token(session_id: uuid.UUID, secret: str) -> str:
    """The refresh token a client holds: its session, which finds the row, and the secret, which proves it current."""
    return f"{session_id}{_REFRESH_TOKEN_SEPARATOR}{secret}"


def parse_refresh_token(refresh_token: str) -> tuple[uuid.UUID, str] | None:
    """The session id and the secret of a refresh token, or None when it has not the shape `format_refresh_token`
    gives."""
    session_id, separator, secret = refresh_token.partition(_REFRESH_TOKEN_SEPARATOR)
    if not separator or not secret:
        return None

    try:
        return uuid.UUID(session_id), secret
    except ValueError:
        return None
