from contextvars import ContextVar
from typing import Final

# The ID of the API request under way, which its log lines carry; unset outside a request
request_id_var: Final[ContextVar[str]] = ContextVar("request_id")
