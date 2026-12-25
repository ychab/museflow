from typing import Final

import pytest

from museflow.application.utils.push import is_push_endpoint_allowed


class TestIsPushEndpointAllowed:
    ALLOWED_ORIGINS: Final[list[str]] = [
        "https://push.example.com",
        "https://*.push.example.org",
        "http://wiremock:8080",
    ]

    @pytest.mark.parametrize(
        "endpoint",
        [
            pytest.param("https://push.example.com/send/abc:DEF-1_2?token=a%2Fb", id="exact"),
            pytest.param("https://push.example.com:443/send", id="default_port"),
            pytest.param("HTTPS://PUSH.example.com/send", id="other_case"),
            pytest.param("https://web.push.example.org/send", id="subdomain"),
            pytest.param("https://a.b.push.example.org/send", id="deep_subdomain"),
            pytest.param("http://wiremock:8080/push/1", id="port"),
        ],
    )
    def test__allowed(self, endpoint: str) -> None:
        assert is_push_endpoint_allowed(endpoint, self.ALLOWED_ORIGINS) is True

    @pytest.mark.parametrize(
        "endpoint",
        [
            pytest.param("", id="empty"),
            pytest.param("push.example.com/send", id="no_scheme"),
            pytest.param("https:///push.example.com/send", id="no_host"),
            pytest.param("https://evil.example.net/send", id="other_host"),
            pytest.param("https://127.0.0.1/send", id="loopback"),
            pytest.param("https://[::1]/send", id="ipv6"),
            pytest.param("https://[::1/send", id="ipv6_broken"),
            pytest.param("http://push.example.com/send", id="other_scheme"),
            pytest.param("https://push.example.com:8443/send", id="other_port"),
            pytest.param("https://push.example.com:99999/send", id="port_out_of_range"),
            pytest.param("http://wiremock/push", id="port_missing"),
            pytest.param("https://push.example.com.evil.net/send", id="allowed_as_prefix"),
            pytest.param("https://evil.net/https://push.example.com/", id="allowed_in_path"),
            pytest.param("https://evil.net?.push.example.org/", id="allowed_in_query"),
            pytest.param("https://push.example.org/send", id="wildcard__domain_itself"),
            pytest.param("https://.push.example.org/send", id="wildcard__empty_label"),
            pytest.param("https://evilpush.example.org/send", id="wildcard__suffix_without_dot"),
            pytest.param("https://evil.net%2f.push.example.org/send", id="wildcard__escaped_slash"),
            pytest.param("https://push.example.com./send", id="trailing_dot"),
            pytest.param("https://push.example.com@evil.net/send", id="user_info__allowed"),
            pytest.param("https://evil.net@push.example.com/send", id="user_info__evil"),
            pytest.param("https://@push.example.com/send", id="user_info__empty"),
            pytest.param("https://push.example.com/send#", id="fragment"),
            pytest.param("https://evil.net#@push.example.com/", id="fragment__user_info"),
            pytest.param("https://evil.net\\@push.example.com/send", id="backslash__evil_first"),
            pytest.param("https://push.example.com\\@evil.net/send", id="backslash__allowed_first"),
            pytest.param("https://evil.net\t.push.example.org/send", id="tab"),
            pytest.param("https://push.example.com/send\n", id="newline"),
            pytest.param("https://push.example.com/a b", id="space"),
            pytest.param("https://push.example.com/\x00", id="nul"),
            pytest.param("https://push\u3002example.com/send", id="unicode_dot"),
        ],
    )
    def test__refused(self, endpoint: str) -> None:
        assert is_push_endpoint_allowed(endpoint, self.ALLOWED_ORIGINS) is False
