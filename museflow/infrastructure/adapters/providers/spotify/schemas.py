import logging
from collections.abc import Sequence
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Annotated
from typing import Any

from pydantic import AfterValidator
from pydantic import AwareDatetime
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import HttpUrl
from pydantic import NonNegativeInt
from pydantic import PositiveInt
from pydantic import StringConstraints
from pydantic import ValidationError
from pydantic import computed_field
from pydantic import field_validator
from pydantic import model_validator

from pydantic_core import PydanticCustomError

from museflow.infrastructure.adapters.providers.spotify.types import LocalUnsupported

logger = logging.getLogger(__name__)

# PostgreSQL stores no NUL character: stripped, as one damaged name is no reason to refuse years of history
type SpotifyHistoryName = Annotated[str, AfterValidator(lambda value: value.replace("\x00", ""))]


class SpotifyToken(BaseModel):
    # A validation error would otherwise show the tokens, and the callback logs it.
    model_config = ConfigDict(hide_input_in_errors=True)

    token_type: str
    access_token: str
    refresh_token: str | None = None  # Sometimes refresh token isn't returned on refresh
    expires_in: NonNegativeInt

    @computed_field
    def expires_at(self) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=self.expires_in)


class SpotifyTrackArtist(BaseModel):
    name: str = Field(..., min_length=1)


class SpotifyImage(BaseModel):
    # Handed to the clients, which load it: a plain https URL, with nothing that breaks out of an HTML attribute
    url: Annotated[str, StringConstraints(max_length=2_048, pattern=r"^https://[^\s\"'<>\\]+$")]
    width: int | None = None  # unknown for some images


class SpotifyAlbum(BaseModel):
    name: str
    # "YYYY", "YYYY-MM" or "YYYY-MM-DD", following `release_date_precision`.
    release_date: str | None = None
    images: list[SpotifyImage] = Field(default_factory=list)

    @field_validator("images", mode="before")
    @classmethod
    def drop_invalid_images(cls, value: object) -> object:
        # A cover is never worth refusing a track, nor the page of a search: a malformed image alone is left out
        if not isinstance(value, list):
            return value

        images: list[SpotifyImage] = []
        for image in value:
            try:
                images.append(SpotifyImage.model_validate(image))
            except ValidationError:
                continue

        if left_out := len(value) - len(images):
            logger.warning(f"Spotify album: {left_out} malformed image(s) left out")

        return images


class SpotifyItem(BaseModel):
    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    href: HttpUrl


class SpotifyPlaylist(SpotifyItem):
    snapshot_id: str
    public: bool
    collaborative: bool


class SpotifyTrack(SpotifyItem):
    is_local: bool

    artists: list[SpotifyTrackArtist]
    album: SpotifyAlbum | None = None

    @model_validator(mode="before")
    @classmethod
    def check_is_local(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("is_local") is True:
            raise PydanticCustomError(
                LocalUnsupported,
                "Unsupported local file",
            )
        return data


class SpotifyCatalogTrack(BaseModel):
    """A track of `GET /tracks`, read for its cover only: no other field can refuse it."""

    album: SpotifyAlbum | None = None


class SpotifyCatalogTracks(BaseModel):
    tracks: list[SpotifyCatalogTrack | None]  # None for an unknown ID


class SpotifyCatalogTrackDuration(BaseModel):
    """A track of `GET /tracks/{id}`, read for its duration only."""

    duration_ms: PositiveInt


class SpotifyPage[T: SpotifyItem](BaseModel):
    items: Sequence[T]
    total: Annotated[int, Field(ge=0)]
    limit: Annotated[int, Field(ge=0)]
    offset: Annotated[int, Field(ge=0)]


class SpotifyErrorDetail(BaseModel):
    # On some errors only, those of the player among them. A code, never a free text: it ends up in the terminal
    reason: Annotated[str, Field(max_length=64, pattern=r"^[A-Z_]+$")] | None = None


class SpotifyErrorBody(BaseModel):
    error: SpotifyErrorDetail


class SpotifyHistoryEntry(BaseModel):
    """An entry of the extended streaming history export: a track, or a podcast episode, which has no track fields."""

    # A validation error ends up in the logs: it must not show what the user listened to
    model_config = ConfigDict(hide_input_in_errors=True)

    ts: AwareDatetime | None = None
    # Strict: the lax mode writes out every digit of a forged 1e999999999, which hangs the process
    ms_played: Annotated[int, Field(strict=True)] = 0
    reason_end: str | None = None
    spotify_track_uri: str | None = None
    master_metadata_track_name: SpotifyHistoryName | None = None
    master_metadata_album_artist_name: SpotifyHistoryName | None = None
    master_metadata_album_album_name: SpotifyHistoryName | None = None

    @field_validator("ts", mode="before")
    @classmethod
    def empty_ts_is_none(cls, value: object) -> object:
        return None if value == "" else value
