from typing import Annotated

from pydantic import BaseModel
from pydantic import Field
from pydantic import HttpUrl
from pydantic import SecretStr
from pydantic import UrlConstraints
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from museflow import BASE_DIR
from museflow.domain.enums import ReasoningEffort


class LLMSettings(BaseModel):
    """Model tuning for one LLM step; `None` leaves the provider's default.

    The reasoning effort is always sent: OpenRouter's reply does not say which effort a provider applied by default,
    so an explicit one is the only way to know, and record, what a call ran at.
    """

    MODEL: str
    REASONING_EFFORT: ReasoningEffort
    MAX_TOKENS: int | None = Field(default=None, gt=0)
    TEMPERATURE: float | None = Field(default=None, ge=0.0, le=2.0)
    FALLBACK_MODELS: list[str] = Field(default_factory=list)

    def with_model(self, model: str | None) -> LLMSettings:
        """Returns these settings with `model` in place of `MODEL`, unchanged when `model` is None (a CLI override)."""
        return self.model_copy(update={"MODEL": model}) if model else self


class OpenRouterSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OPENROUTER_",
        env_nested_delimiter="__",  # OPENROUTER_ENRICHER__MODEL=...
        nested_model_default_partial_update=True,  # a single nested override keeps the step's other defaults
        env_file=[BASE_DIR / ".env"],
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # A refused value stays out of the error, printed at startup: it may be a key or a password, and a model
        # validator's error would hold every value of the class
        hide_input_in_errors=True,
    )

    API_KEY: SecretStr

    # HTTPS only: every request carries the API key and the user's listening history
    BASE_URL: Annotated[HttpUrl, UrlConstraints(allowed_schemes=["https"])] = Field(
        default=HttpUrl("https://openrouter.ai/api/v1/")
    )
    # Off only for a local test server with a self-signed certificate (WireMock)
    VERIFY_SSL: bool = True

    # The efforts are each model's default in OpenRouter's catalogue, made explicit (`reasoning.default_effort`).
    # MAX_TOKENS caps what one reply may cost, the reasoning tokens included: about 2x the longest output measured per
    # step, so that it only stops a runaway reply. The enricher's grows with its batch size.
    ADVISOR: LLMSettings = LLMSettings(
        MODEL="anthropic/claude-sonnet-5.5",
        REASONING_EFFORT=ReasoningEffort.HIGH,
        MAX_TOKENS=16_384,
    )

    ENRICHER: LLMSettings = LLMSettings(
        MODEL="google/gemini-3.1-flash-lite",
        REASONING_EFFORT=ReasoningEffort.MINIMAL,
        MAX_TOKENS=49_152,
    )

    PROFILER_SEGMENT: LLMSettings = LLMSettings(
        MODEL="google/gemini-3.1-flash-lite",
        REASONING_EFFORT=ReasoningEffort.MINIMAL,
        MAX_TOKENS=4_096,
    )
    # Low effort: same profile as the default effort for 56% less on the merge step, as measured.
    # This model rejects `none`.
    PROFILER_MERGE: LLMSettings = LLMSettings(
        MODEL="google/gemini-3.5-flash",
        REASONING_EFFORT=ReasoningEffort.LOW,
        MAX_TOKENS=4_096,
    )
    PROFILER_REFLECT: LLMSettings = LLMSettings(
        MODEL="google/gemini-3.1-pro-preview",
        REASONING_EFFORT=ReasoningEffort.MEDIUM,
        MAX_TOKENS=12_288,
    )

    # Zero Data Retention: our prompts carry the user's listening history. Accepted risk: unless the OpenRouter
    # account is set to "ZDR only", it also allows endpoints that may keep a prompt to detect abuse, never to train.
    # Narrows the models available; `data_collection: deny` is sent either way.
    ZDR: bool = True

    HTTP_TIMEOUT: float = 180.0
    HTTP_MAX_RETRIES: int = 10
    HTTP_MAX_RETRY_WAIT: int = 120

    VALIDATION_MAX_RETRIES: int = Field(default=2, ge=0)


openrouter_settings = OpenRouterSettings()
