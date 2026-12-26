from pathlib import Path
from typing import Final

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import HttpUrl
from pydantic import TypeAdapter
from pydantic import field_validator

import yaml

from museflow.domain.const import GENRE_MACRO_TAGS
from museflow.domain.const import GENRE_MESO_TAGS
from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import Track
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.types import LocaleCode

TRACKS_PATH: Final[Path] = Path(__file__).parent / "tracks.yaml"


class TrackReference(BaseModel):
    """A public track with its reference tags, which the enricher's answers are scored against."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1)
    artist: str = Field(min_length=1)
    macro: GenreTag
    mesos: list[GenreTag] = Field(min_length=1)  # every acceptable one: any of them is right
    locales: list[LocaleCode]  # empty for an instrumental
    moods: list[MoodTag] = Field(min_length=1, max_length=3)
    source: HttpUrl  # a public page on the track, or on its album or artist

    @field_validator("macro")
    @classmethod
    def _check_macro(cls, macro: GenreTag) -> GenreTag:
        if macro not in GENRE_MACRO_TAGS:
            raise ValueError(f"Not a macro genre: {macro}")
        return macro

    @field_validator("mesos")
    @classmethod
    def _check_mesos(cls, mesos: list[GenreTag]) -> list[GenreTag]:
        if unknown := set(mesos) - set(GENRE_MESO_TAGS):
            raise ValueError(f"Not meso genres: {', '.join(sorted(unknown))}")
        return mesos

    def to_track(self) -> Track:
        return Track(
            name=self.title,
            artists=[self.artist],
            # A track must have a link: this one leads nowhere, and the enricher never sends it
            provider_links=[ProviderLink(provider=MusicProvider.SPOTIFY, provider_id="eval")],
        )


TrackReferencesAdapter: Final[TypeAdapter[list[TrackReference]]] = TypeAdapter(list[TrackReference])


def load_references() -> list[TrackReference]:
    return TrackReferencesAdapter.validate_python(yaml.safe_load(TRACKS_PATH.read_text(encoding="utf-8")))
