from typing import Annotated

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import StringConstraints

from museflow.infrastructure.entrypoints.api.const import PROVIDER_TRACK_ID_MAX_LENGTH

# Letters and digits only: anything else would slip other IDs, or another path, into the provider's request
type ProviderTrackId = Annotated[
    str, StringConstraints(min_length=1, max_length=PROVIDER_TRACK_ID_MAX_LENGTH, pattern=r"^[0-9A-Za-z]+$")
]


class PageResponse[T](BaseModel):
    """One page of a collection, paged by offset."""

    model_config = ConfigDict(from_attributes=True)

    items: list[T]
    total: int = Field(description="How many items the whole collection holds, all pages together")
    limit: int
    offset: int


class CursorPageResponse[T](BaseModel):
    """One page of a collection, paged by cursor: send `next_cursor` back for the next page."""

    items: list[T]
    next_cursor: str | None = Field(description="The cursor of the next page; null on the last one")


class SuccessResponse(BaseModel):
    message: str
