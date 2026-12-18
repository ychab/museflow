from enum import StrEnum
from typing import Final

from opentelemetry import metrics
from opentelemetry.metrics import Counter
from opentelemetry.metrics import Meter


class EmailPurpose(StrEnum):
    # One per message of `UserNotifierPort`
    REGISTRATION_LINK = "registration_link"
    REGISTRATION_NOTICE = "registration_notice"
    REGISTRATION_DECOY = "registration_decoy"
    PASSWORD_RESET_LINK = "password_reset_link"
    PASSWORD_RESET_DECOY = "password_reset_decoy"
    PASSWORD_CHANGE_NOTICE = "password_change_notice"
    EMAIL_CHANGE_LINK = "email_change_link"
    EMAIL_CHANGE_ATTEMPT_NOTICE = "email_change_attempt_notice"
    EMAIL_CHANGE_DECOY = "email_change_decoy"
    EMAIL_CHANGE_NOTICE = "email_change_notice"


class EmailOutcome(StrEnum):
    SENT = "sent"  # taken by the SMTP relay, which may still fail to deliver it
    FAILED = "failed"


class EmailMetrics:
    _meter: Final[Meter] = metrics.get_meter("museflow")

    _PURPOSE: Final[str] = "museflow.email.purpose"
    _OUTCOME: Final[str] = "museflow.email.outcome"

    _sent: Final[Counter] = _meter.create_counter(
        "museflow.email.sent",
        unit="{email}",
        description="Emails handed to the SMTP relay, taken or not",
    )

    @classmethod
    def record_sent(cls, purpose: EmailPurpose, outcome: EmailOutcome) -> None:
        cls._sent.add(1, {cls._PURPOSE: purpose, cls._OUTCOME: outcome})
