from typing import Annotated

from pydantic import Field

from museflow.application.types import Storable
from museflow.domain.const import TRACK_NAME_MAX_LENGTH

TrackNameFilter = Annotated[str, Field(min_length=1, max_length=TRACK_NAME_MAX_LENGTH), Storable]
