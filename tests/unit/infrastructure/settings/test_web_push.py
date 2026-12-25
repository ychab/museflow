from pydantic import ValidationError

import pytest

from museflow.infrastructure.settings.web_push import WebPushSettings


class TestWebPushSettings:
    def test__vapid_private_key__out_of_the_repr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        private_key = "IvxiRA7VvgSuA-T35zmogO11s4t5X2qdLjzUnWfuNgs"
        monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", private_key)

        settings = WebPushSettings(_env_file=None)

        assert settings.VAPID_PRIVATE_KEY is not None
        assert private_key not in repr(settings)

    def test__vapid_private_key__empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", "")
        monkeypatch.setenv("WEB_PUSH_VAPID_SUBJECT", "")

        settings = WebPushSettings(_env_file=None)

        assert settings.VAPID_PRIVATE_KEY is None
        assert settings.VAPID_SUBJECT is None
        assert settings.vapid_public_key is None

    @pytest.mark.parametrize(
        "private_key",
        [
            pytest.param("leaky-key", id="too_short"),
            pytest.param("IvxiRA7VvgSuA-T35zmogO11s4t5X2qdLjzUnWfuNgs=", id="padded"),
            pytest.param("A" * 43, id="zero"),
            pytest.param("_" * 42 + "8", id="above_the_order_of_the_curve"),
        ],
    )
    def test__vapid_private_key__invalid(self, private_key: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", private_key)

        with pytest.raises(ValidationError, match="VAPID_PRIVATE_KEY") as exc_info:
            WebPushSettings(_env_file=None)

        assert private_key not in str(exc_info.value)

    def test__vapid_subject__missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", "IvxiRA7VvgSuA-T35zmogO11s4t5X2qdLjzUnWfuNgs")
        monkeypatch.setenv("WEB_PUSH_VAPID_SUBJECT", "")

        with pytest.raises(ValidationError, match="needs WEB_PUSH_VAPID_SUBJECT"):
            WebPushSettings(_env_file=None)

    @pytest.mark.parametrize(
        "origin",
        [
            pytest.param("push.example.com", id="no_scheme"),
            pytest.param("https://push.example.com/", id="path"),
            pytest.param("https://push.*.com", id="wildcard_inside"),
            pytest.param("https://*", id="wildcard_alone"),
        ],
    )
    def test__endpoint_origins__invalid(self, origin: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WEB_PUSH_ENDPOINT_ORIGINS", f'["{origin}"]')

        with pytest.raises(ValidationError, match="ENDPOINT_ORIGINS"):
            WebPushSettings(_env_file=None)
