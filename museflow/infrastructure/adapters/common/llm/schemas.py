from decimal import Decimal
from typing import Literal

from pydantic import BaseModel
from pydantic import Field
from pydantic import JsonValue

from museflow.domain.enums import ReasoningEffort
from museflow.infrastructure.adapters.common.llm.json_schema import JsonSchemaProperty

# --- Request models ---


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class JsonSchemaFormat(BaseModel):
    name: str
    strict: bool = True
    schema_: JsonSchemaProperty = Field(serialization_alias="schema")


class ResponseFormat(BaseModel):
    type: Literal["json_schema"] = "json_schema"
    json_schema: JsonSchemaFormat


class ReasoningConfig(BaseModel):
    effort: ReasoningEffort


class ProviderPreferences(BaseModel):
    require_parameters: bool = True  # only route to endpoints supporting every parameter sent (response_format)
    zdr: bool
    data_collection: Literal["allow", "deny"] = "deny"


class ChatCompletionRequest(BaseModel):
    model: str
    models: list[str] | None = None  # fallback chain, in priority order
    messages: list[ChatMessage]
    response_format: ResponseFormat
    max_tokens: int | None = None
    temperature: float | None = None
    reasoning: ReasoningConfig | None = None
    provider: ProviderPreferences


# --- Response models ---


class ChatResponseMessage(BaseModel):
    role: str | None = None
    content: str | None = None
    refusal: str | None = None


class ChatChoice(BaseModel):
    message: ChatResponseMessage | None = None
    finish_reason: str | None = None


class ErrorMetadata(BaseModel):
    provider_name: str | None = None
    raw: JsonValue = None  # the upstream provider's own error, as it sent it
    reasons: list[str] | None = None  # set by moderation only, next to `flagged_input` (never surfaced: user content)
    limit_source: str | None = None  # the budget that refused the request (402, 403)


class ChatCompletionError(BaseModel):
    code: int | str | None = None
    message: str = ""
    metadata: ErrorMetadata | None = None


class CompletionTokensDetails(BaseModel):
    reasoning_tokens: int | None = None


class ChatUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0  # reasoning tokens included
    completion_tokens_details: CompletionTokensDetails | None = None
    cost: Decimal | None = None  # in OpenRouter credits, i.e. USD


class ChatCompletionResponse(BaseModel):
    model: str | None = None  # the model actually used, which differs from the requested one on fallback
    choices: list[ChatChoice] = Field(default_factory=list)
    error: ChatCompletionError | None = None
    usage: ChatUsage | None = None  # always sent by OpenRouter for non-streaming completions


class ErrorResponse(BaseModel):
    error: ChatCompletionError


# --- Model catalog ---


class CatalogReasoning(BaseModel):
    supported_efforts: list[str] = Field(default_factory=list)


class CatalogModel(BaseModel):
    id: str
    supported_parameters: list[str] = Field(default_factory=list)  # union over the model's provider endpoints
    reasoning: CatalogReasoning | None = None  # absent for a model that does not reason


class ModelCatalogResponse(BaseModel):
    data: list[CatalogModel]


class ZdrEndpoint(BaseModel):
    model_id: str
    supported_parameters: list[str] = Field(default_factory=list)


class ZdrEndpointsResponse(BaseModel):
    data: list[ZdrEndpoint]
