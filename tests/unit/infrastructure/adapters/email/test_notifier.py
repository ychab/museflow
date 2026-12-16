from unittest import mock

from pydantic import HttpUrl

import pytest
from opentelemetry.sdk.metrics.export import NumberDataPoint

from museflow.application.ports.email import EmailSenderPort
from museflow.domain.enums import Locale
from museflow.domain.exceptions import EmailSendError
from museflow.infrastructure.adapters.email.notifier import EmailUserNotifier

from tests.conftest import MetricsCollector


class TestEmailUserNotifier:
    @pytest.fixture
    def mock_email_sender(self) -> mock.AsyncMock:
        return mock.AsyncMock(spec=EmailSenderPort)

    @pytest.fixture
    def notifier(self, mock_email_sender: mock.AsyncMock) -> EmailUserNotifier:
        return EmailUserNotifier(
            mock_email_sender,
            web_base_url=HttpUrl("https://app.example.com"),
            decoy_recipient="decoy@example.com",
        )

    async def test__metrics__one_purpose_per_message(
        self,
        notifier: EmailUserNotifier,
        collect_metrics: MetricsCollector,
    ) -> None:
        await notifier.send_registration_link("jane@example.com", "token", Locale.EN)
        await notifier.send_registration_notice("jane@example.com", Locale.EN)
        await notifier.send_password_reset_link("jane@example.com", "token", Locale.EN)
        await notifier.send_password_reset_decoy()
        await notifier.send_password_change_notice("jane@example.com", Locale.EN)
        await notifier.send_email_change_link("jane@example.com", "token", Locale.EN)
        await notifier.send_email_change_attempt_notice("jane@example.com", Locale.EN)
        await notifier.send_email_change_notice("jane@example.com", Locale.EN)

        points = collect_metrics()["museflow.email.sent"]
        assert [point.attributes for point in points] == [
            {"museflow.email.purpose": "registration_link", "museflow.email.outcome": "sent"},
            {"museflow.email.purpose": "registration_notice", "museflow.email.outcome": "sent"},
            {"museflow.email.purpose": "password_reset_link", "museflow.email.outcome": "sent"},
            {"museflow.email.purpose": "password_reset_decoy", "museflow.email.outcome": "sent"},
            {"museflow.email.purpose": "password_change_notice", "museflow.email.outcome": "sent"},
            {"museflow.email.purpose": "email_change_link", "museflow.email.outcome": "sent"},
            {"museflow.email.purpose": "email_change_attempt_notice", "museflow.email.outcome": "sent"},
            {"museflow.email.purpose": "email_change_notice", "museflow.email.outcome": "sent"},
        ]

    async def test__metrics__not_sent(
        self,
        notifier: EmailUserNotifier,
        mock_email_sender: mock.AsyncMock,
        collect_metrics: MetricsCollector,
    ) -> None:
        mock_email_sender.send.side_effect = EmailSendError("The email server did not take the email")

        with pytest.raises(EmailSendError):
            await notifier.send_registration_link("jane@example.com", "token", Locale.EN)

        [email] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email, NumberDataPoint)
        assert email.value == 1
        assert email.attributes == {
            "museflow.email.purpose": "registration_link",
            "museflow.email.outcome": "failed",
        }
