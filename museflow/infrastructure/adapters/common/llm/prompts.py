from typing import Final

from museflow.domain.enums import Locale

_LANGUAGES: Final[dict[Locale, str]] = {
    Locale.EN: "English",
    Locale.FR: "French",
    Locale.ES: "Spanish",
}


def language_rule(locale: Locale) -> str:
    """The rule that has a model write its prose in the user's language, its examples being in English."""
    return (
        f"Write every free text value of the JSON in {_LANGUAGES[locale]}, even where the examples are in English. "
        "Never translate the names of artists and tracks, the genre and mood tags, nor the keys."
    )
