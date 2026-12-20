from typing import Final

from pydantic import AfterValidator
from pydantic import BeforeValidator

from pydantic_core import PydanticCustomError

from museflow.domain.utils.text import has_unstorable_chars
from museflow.domain.utils.text import strip_control_chars

# Far above any text a user writes: cleaning reads every character, so a longer one goes as is to the bound of its type
CLEANED_TEXT_RAW_MAX_LENGTH: Final[int] = 10_000


def _clean(value: object) -> object:
    if isinstance(value, str) and len(value) <= CLEANED_TEXT_RAW_MAX_LENGTH:
        return strip_control_chars(value)
    return value


def _check_storable(value: str) -> str:
    if has_unstorable_chars(value):
        raise PydanticCustomError("text_unstorable", "Text should not contain a NUL or a broken character")
    return value


# One of the two ends the type of every free text: `Annotated[str, Field(min_length=1, max_length=...), Cleaned]`.
# Cleaned: a text to be read (a title, a prompt). Last, it still runs before the bounds: a text of spaces is empty
Cleaned: Final[BeforeValidator] = BeforeValidator(_clean)
# Storable: a text that finds something (a name, a filter), refused rather than changed into one that finds another
Storable: Final[AfterValidator] = AfterValidator(_check_storable)
