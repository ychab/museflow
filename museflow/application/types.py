from typing import Annotated
from typing import Final

from pydantic import AfterValidator
from pydantic import Field

from museflow.domain.utils.text import strip_control_chars

# Far above any text a user writes: an oversized one is refused before the cleaning, which reads every character
CLEANED_TEXT_RAW_MAX_LENGTH: Final[int] = 10_000

# A text the user writes, to be shown. Bound it on top: a bound applies to the cleaned text, so that one of spaces is
# refused as an empty one
CleanedText = Annotated[str, Field(max_length=CLEANED_TEXT_RAW_MAX_LENGTH), AfterValidator(strip_control_chars)]
