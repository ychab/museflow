import uuid
from typing import Annotated

from fastapi import File
from fastapi import UploadFile

from pydantic import BaseModel
from pydantic import Field

from museflow.domain.const import ALBUM_COVER_SMALL_MIN_WIDTH
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.infrastructure.entrypoints.api.const import HISTORY_ARCHIVE_MAX_SIZE_MB
from museflow.infrastructure.entrypoints.api.const import TRACK_BATCH_DELETE_MAX


class TrackProviderLinkResponse(BaseModel):
    provider: MusicProvider
    provider_id: str = Field(description="The track's ID at the provider")
    url: str = Field(description="The track's page at the provider, to listen to it")


class AlbumCoverResponse(BaseModel):
    small: str = Field(
        description=f"For a thumbnail: at least {ALBUM_COVER_SMALL_MIN_WIDTH} pixels wide when the provider has one "
        "that wide"
    )
    large: str = Field(description="The widest the provider has")


class TrackCoversResponse(BaseModel):
    provider: MusicProvider = Field(description="The provider serving the images, whose display rules apply")
    covers: dict[str, AlbumCoverResponse | None] = Field(
        description="By the track's ID at the provider: none for a track without a cover, or one the provider doesn't "
        "know. A track not reached in time is left out: ask for it again later"
    )


class TrackResponse(BaseModel):
    id: uuid.UUID
    name: str
    artists: list[str]
    album_name: str | None
    played_count: int = Field(description="How many times the user played it, from the imported history")
    score: int | None = Field(description="The user's rating; null while unrated")
    genres: list[GenreTag] = Field(description="From the broadest to the most specific; empty until enriched")
    moods: list[MoodTag] = Field(description="Empty until enriched")
    locales: list[str] | None = Field(
        description="The languages sung, ISO 639-1 codes: empty when none is, null until enriched"
    )
    provider_links: list[TrackProviderLinkResponse]


class TrackBatchDeleteRequest(BaseModel):
    provider: MusicProvider = Field(description="Only the tracks linked to this provider are deleted")
    track_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=TRACK_BATCH_DELETE_MAX,
        description="The tracks to delete; the IDs of tracks the user doesn't have are ignored",
    )


class TrackBatchDeleteResponse(BaseModel):
    deleted_count: int = Field(description="The tracks deleted, which the IDs of unknown tracks don't count")


class TrackHistoryImportRequest(BaseModel):
    archive: Annotated[
        UploadFile,
        File(
            description=(
                "The zip archive of the extended streaming history, as Spotify delivers it: "
                f"{HISTORY_ARCHIVE_MAX_SIZE_MB} MB at most"
            )
        ),
    ]
    provider: MusicProvider = Field(
        default=MusicProvider.SPOTIFY, description="The music provider the export comes from"
    )
    purge: bool = Field(default=False, description="Purges the existing tracks before the import")
