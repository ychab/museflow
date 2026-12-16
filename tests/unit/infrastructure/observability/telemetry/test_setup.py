from collections.abc import Iterator
from typing import Final
from unittest import mock

import httpx

import pytest
from opentelemetry.instrumentation.httpx import RequestInfo
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.semconv._incubating.attributes.http_attributes import HTTP_TARGET
from opentelemetry.semconv._incubating.attributes.http_attributes import HTTP_URL
from opentelemetry.semconv._incubating.metrics.http_metrics import HTTP_SERVER_REQUEST_BODY_SIZE
from opentelemetry.semconv._incubating.metrics.http_metrics import HTTP_SERVER_RESPONSE_BODY_SIZE
from opentelemetry.semconv.attributes.url_attributes import URL_FULL
from opentelemetry.semconv.attributes.url_attributes import URL_QUERY
from opentelemetry.semconv.metrics.http_metrics import HTTP_CLIENT_REQUEST_DURATION
from opentelemetry.semconv.metrics.http_metrics import HTTP_SERVER_REQUEST_DURATION
from opentelemetry.trace import Span

from museflow.infrastructure.observability.telemetry.setup import configure_telemetry
from museflow.infrastructure.observability.telemetry.setup import drop_client_url_query
from museflow.infrastructure.observability.telemetry.setup import drop_server_url_query
from museflow.infrastructure.observability.telemetry.setup import shutdown_telemetry
from museflow.infrastructure.settings.app import app_settings

TARGET_PATH: Final[str] = "museflow.infrastructure.observability.telemetry.setup"


class TestConfigureTelemetry:
    @pytest.fixture
    def mock_set_tracer_provider(self) -> Iterator[mock.Mock]:
        # The global provider is set once per process: never the test process's
        with mock.patch(f"{TARGET_PATH}.trace.set_tracer_provider") as patched:
            yield patched

        # The provider built stops its export thread
        if patched.called:
            patched.call_args.args[0].shutdown()

    @pytest.fixture
    def mock_set_meter_provider(self) -> Iterator[mock.Mock]:
        with mock.patch(f"{TARGET_PATH}.metrics.set_meter_provider") as patched:
            yield patched

        # The provider built stops its export thread
        if patched.called:
            patched.call_args.args[0].shutdown()

    @pytest.fixture
    def mock_periodic_exporting_metric_reader(self) -> Iterator[mock.Mock]:
        # Read in the test instead of sent to an endpoint
        with mock.patch(
            f"{TARGET_PATH}.PeriodicExportingMetricReader", return_value=InMemoryMetricReader()
        ) as patched:
            yield patched

    @pytest.fixture
    def mock_httpx_instrumentor(self) -> Iterator[mock.Mock]:
        with mock.patch(f"{TARGET_PATH}.HTTPXClientInstrumentor") as patched:
            yield patched

    @pytest.fixture
    def mock_celery_instrumentor(self) -> Iterator[mock.Mock]:
        with mock.patch(f"{TARGET_PATH}.CeleryInstrumentor") as patched:
            yield patched

    def test__nominal(
        self,
        monkeypatch: pytest.MonkeyPatch,
        mock_set_tracer_provider: mock.Mock,
        mock_set_meter_provider: mock.Mock,
        mock_httpx_instrumentor: mock.Mock,
        mock_celery_instrumentor: mock.Mock,
    ) -> None:
        monkeypatch.setattr(app_settings, "TELEMETRY_ENABLED", True)

        configure_telemetry("museflow-api")

        tracer_provider = mock_set_tracer_provider.call_args.args[0]
        assert tracer_provider.resource.attributes[SERVICE_NAME] == "museflow-api"
        mock_httpx_instrumentor.return_value.instrument.assert_called_once_with(
            async_request_hook=drop_client_url_query
        )
        mock_celery_instrumentor.return_value.instrument.assert_called_once_with()

    def test__metrics__views(
        self,
        monkeypatch: pytest.MonkeyPatch,
        mock_set_tracer_provider: mock.Mock,
        mock_set_meter_provider: mock.Mock,
        mock_periodic_exporting_metric_reader: mock.Mock,
        mock_httpx_instrumentor: mock.Mock,
        mock_celery_instrumentor: mock.Mock,
    ) -> None:
        monkeypatch.setattr(app_settings, "TELEMETRY_ENABLED", True)

        configure_telemetry("museflow-api")
        meter = mock_set_meter_provider.call_args.args[0].get_meter("tests")
        meter.create_histogram(HTTP_SERVER_REQUEST_DURATION, unit="s").record(0.3)
        meter.create_histogram(HTTP_CLIENT_REQUEST_DURATION, unit="s").record(1.2)
        meter.create_histogram(HTTP_SERVER_REQUEST_BODY_SIZE, unit="By").record(512)
        meter.create_histogram(HTTP_SERVER_RESPONSE_BODY_SIZE, unit="By").record(2048)
        meter.create_histogram("flower.task.runtime.seconds").record(
            42, {"task": "taste.build", "worker": "celery@pod-1"}
        )

        metrics_data = mock_periodic_exporting_metric_reader.return_value.get_metrics_data()
        resource_metrics = metrics_data.resource_metrics[0]
        assert resource_metrics.resource.attributes[SERVICE_NAME] == "museflow-api"
        exported = [metric for scope in resource_metrics.scope_metrics for metric in scope.metrics]
        assert [metric.name for metric in exported] == [
            HTTP_SERVER_REQUEST_DURATION,
            HTTP_CLIENT_REQUEST_DURATION,
            "flower.task.runtime.seconds",
        ]
        assert tuple(exported[0].data.data_points[0].explicit_bounds) == (0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
        assert tuple(exported[1].data.data_points[0].explicit_bounds) == (0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
        assert exported[2].data.data_points[0].attributes == {"task": "taste.build"}

    def test__disabled(
        self,
        monkeypatch: pytest.MonkeyPatch,
        mock_set_tracer_provider: mock.Mock,
        mock_set_meter_provider: mock.Mock,
    ) -> None:
        monkeypatch.setattr(app_settings, "TELEMETRY_ENABLED", False)

        configure_telemetry("museflow-api")

        mock_set_tracer_provider.assert_not_called()
        mock_set_meter_provider.assert_not_called()


class TestShutdownTelemetry:
    @pytest.fixture
    def mock_tracer_provider(self) -> Iterator[mock.Mock]:
        provider = mock.Mock(spec=TracerProvider)
        with mock.patch(f"{TARGET_PATH}.trace.get_tracer_provider", return_value=provider):
            yield provider

    @pytest.fixture
    def mock_meter_provider(self) -> Iterator[mock.Mock]:
        provider = mock.Mock(spec=MeterProvider)
        with mock.patch(f"{TARGET_PATH}.metrics.get_meter_provider", return_value=provider):
            yield provider

    def test__nominal(self, mock_tracer_provider: mock.Mock, mock_meter_provider: mock.Mock) -> None:
        shutdown_telemetry()

        mock_tracer_provider.shutdown.assert_called_once_with()
        mock_meter_provider.shutdown.assert_called_once_with()


class TestDropServerUrlQuery:
    def test__nominal(self) -> None:
        attributes = {HTTP_TARGET: "/api/v1/tracks?artist=Alice", URL_QUERY: "artist=Alice"}

        with TracerProvider().get_tracer("tests").start_as_current_span("GET", attributes=attributes) as span:
            drop_server_url_query(span, {})

        assert isinstance(span, ReadableSpan)
        assert span.attributes == {HTTP_TARGET: "/api/v1/tracks", URL_QUERY: ""}


class TestDropClientUrlQuery:
    @pytest.mark.parametrize("attribute", [HTTP_URL, URL_FULL])
    async def test__nominal(self, attribute: str) -> None:
        url = httpx.URL("https://api.spotify.com/v1/search?q=artist%3AAlice&type=track")
        request = RequestInfo(method=b"GET", url=url, headers=None, stream=None, extensions=None)
        tracer = TracerProvider().get_tracer("tests")

        with tracer.start_as_current_span("GET", attributes={attribute: str(url)}) as span:
            await drop_client_url_query(span, request)

        assert isinstance(span, ReadableSpan)
        assert span.attributes == {attribute: "https://api.spotify.com/v1/search"}

    async def test__span__not_recording(self) -> None:
        url = httpx.URL("https://api.spotify.com/v1/search?q=artist%3AAlice")
        request = RequestInfo(method=b"GET", url=url, headers=None, stream=None, extensions=None)
        # Not a span of the SDK: the no-op one of a process where tracing is off
        span = mock.Mock(spec=Span)

        await drop_client_url_query(span, request)

        span.set_attribute.assert_not_called()
