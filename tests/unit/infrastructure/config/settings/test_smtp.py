from pydantic import ValidationError

import pytest

from museflow.infrastructure.config.settings.smtp import SmtpSettings


class TestSmtpSettings:
    @pytest.mark.parametrize(
        ("credentials", "message"),
        [
            ({"SMTP_USERNAME": "noreply@example.com", "SMTP_PASSWORD": ""}, "go together"),
            ({"SMTP_USERNAME": "", "SMTP_PASSWORD": "leaky-password"}, "go together"),
            ({"SMTP_USERNAME": "noreply@example.com", "SMTP_PASSWORD": "leaky-password"}, "not to travel in clear"),
        ],
        ids=["password_missing", "username_missing", "security_none"],
    )
    def test__credentials__invalid(
        self,
        credentials: dict[str, str],
        message: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SMTP_SECURITY", "none")
        for name, value in credentials.items():
            monkeypatch.setenv(name, value)

        with pytest.raises(ValidationError, match=message) as exc_info:
            SmtpSettings(_env_file=None)

        assert "leaky-password" not in str(exc_info.value)

    def test__credentials__encrypted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SMTP_SECURITY", "starttls")
        monkeypatch.setenv("SMTP_USERNAME", "noreply@example.com")
        monkeypatch.setenv("SMTP_PASSWORD", "leaky-password")

        settings = SmtpSettings(_env_file=None)

        assert settings.PASSWORD is not None
        assert settings.PASSWORD.get_secret_value() == "leaky-password"
        assert "leaky-password" not in repr(settings)
