import uuid
from datetime import datetime
from datetime import timedelta
from decimal import Decimal

from pydantic import BaseModel
from pydantic import Field

from museflow.application.inputs.track import ProviderLinkEntryInput
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import ReasoningEffort


class LLMUsageEntryInput(BaseModel):
    """One exported LLM usage row.

    The profile travels by name and the playlist by its ID at the provider, as our own IDs change across databases.
    """

    run_id: uuid.UUID
    operation: LLMOperation
    profile_name: str | None = None
    playlist_link: ProviderLinkEntryInput | None = None
    step: str
    model: str
    reasoning_effort: ReasoningEffort
    calls: int = Field(ge=0)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    reasoning_tokens: int = Field(ge=0)
    cost: Decimal = Field(ge=0)
    duration: timedelta
    created_at: datetime
