from typing import Self

import httpx

from pydantic import ValidationError

from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyErrorBody


class SpotifyTokenExpiredError(Exception): ...


class SpotifyRefreshTokenInvalidError(Exception): ...


class SpotifyApiError(Exception):
    def __init__(self, status_code: int, reason: str | None = None) -> None:
        super().__init__(f"HTTP {status_code}, reason {reason}")
        self.status_code = status_code
        self.reason = reason

    @classmethod
    def from_response(cls, response: httpx.Response) -> Self:
        try:
            reason = SpotifyErrorBody.model_validate_json(response.content).error.reason
        except ValidationError:  # an empty body, or an error of a proxy in front of the API
            reason = None

        return cls(status_code=response.status_code, reason=reason)
