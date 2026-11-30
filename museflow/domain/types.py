from decimal import Decimal
from typing import Literal

from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import RateLimitScope
from museflow.domain.enums import SortOrder
from museflow.domain.enums import TrackOrderBy
from museflow.domain.value_objects.rate_limit import RateLimit

type TrackOrdering = list[tuple[TrackOrderBy, SortOrder]]
type LocaleCode = str  # ISO 639-1 two-letter lowercase language code, e.g. "fr", "en"
type ProviderPageErrorCodes = Literal["unsupported_local_files"]
type LLMBudgetAmounts = dict[LLMBudgetPeriod, Decimal]  # the most a user may spend per period, in USD
type RateLimits = dict[RateLimitScope, RateLimit]  # the limit of each scope a flow counts against
