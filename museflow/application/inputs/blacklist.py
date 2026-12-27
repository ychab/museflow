from typing import Annotated

from pydantic import StringConstraints

from museflow.application.types import Storable
from museflow.domain.const import TRACK_NAME_MAX_LENGTH

# A blank name would be blacklisted under an empty fingerprint, matching no track
type BlacklistName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TRACK_NAME_MAX_LENGTH), Storable
]
