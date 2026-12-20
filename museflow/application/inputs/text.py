from typing import Annotated

from pydantic import AfterValidator

from museflow.domain.utils.text import strip_control_chars

# A text the user writes, to be shown. Bound it on top: a bound applies to the cleaned text, so that one of spaces is
# refused as an empty one
CleanedText = Annotated[str, AfterValidator(strip_control_chars)]
