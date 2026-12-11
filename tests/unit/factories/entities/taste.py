from typing import Any

from polyfactory import Use
from polyfactory.factories import DataclassFactory
from polyfactory.factories import TypedDictFactory

from museflow.domain.entities.taste import TasteProfile
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.value_objects.taste import TasteEra
from museflow.domain.value_objects.taste import TasteProfileData
from museflow.domain.value_objects.taste import TechnicalFingerprint


class TechnicalFingerprintFactory(TypedDictFactory[TechnicalFingerprint]):
    __model__ = TechnicalFingerprint
    __set_as_default_factory_for_type__ = True


class TasteEraFactory(TypedDictFactory[TasteEra]):
    __model__ = TasteEra
    __set_as_default_factory_for_type__ = True

    # Use() is intentional here: auto-resolution alone is insufficient for nested TypedDicts.
    technical_fingerprint = Use(TechnicalFingerprintFactory.build)
    periods = 1  # a segment's era: a drawn count would cross the cap on the periods an era absorbs


class TasteProfileDataFactory(TypedDictFactory[TasteProfileData]):
    __model__ = TasteProfileData
    __set_as_default_factory_for_type__ = True


class TasteProfileFactory(DataclassFactory[TasteProfile]):
    __model__ = TasteProfile

    name = Use(DataclassFactory.__faker__.slug)

    profiler_metadata: dict[str, Any] = {
        "gateway": "openrouter",
        "steps": {
            "segment": {"model": "google/gemini-2.5-flash-lite"},
            "merge": {"model": "google/gemini-2.5-flash"},
            "reflect": {"model": "google/gemini-2.5-pro"},
        },
        "seeds": {"periods": 20, "plays_covered": 1.0},
    }
    status = TasteProfileStatus.FINISHED
