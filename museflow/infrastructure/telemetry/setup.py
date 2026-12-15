from typing import Any
from typing import Final

from opentelemetry import metrics
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.celery import CeleryInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.httpx import RequestInfo
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import DropAggregation
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import SERVICE_NAME
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Span as SdkSpan
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.semconv._incubating.attributes.http_attributes import HTTP_TARGET
from opentelemetry.semconv._incubating.attributes.http_attributes import HTTP_URL
from opentelemetry.semconv._incubating.metrics.http_metrics import HTTP_SERVER_REQUEST_BODY_SIZE
from opentelemetry.semconv._incubating.metrics.http_metrics import HTTP_SERVER_RESPONSE_BODY_SIZE
from opentelemetry.semconv.attributes.url_attributes import URL_FULL
from opentelemetry.semconv.attributes.url_attributes import URL_QUERY
from opentelemetry.semconv.metrics.http_metrics import HTTP_CLIENT_REQUEST_DURATION
from opentelemetry.semconv.metrics.http_metrics import HTTP_SERVER_REQUEST_DURATION
from opentelemetry.trace import Span

from museflow.infrastructure.config.settings.app import app_settings

# The attributes a span of a request records its URL in, under the old or the stable conventions, as
# OTEL_SEMCONV_STABILITY_OPT_IN picks
_URL_ATTRIBUTES: Final[tuple[str, ...]] = (HTTP_URL, URL_FULL, HTTP_TARGET)

# In seconds. Every bucket is a series of its own, per route and status: the free tier of a hosted backend counts
# them. Nine instead of the fourteen of the conventions.
_HTTP_DURATION_BUCKETS: Final[tuple[float, ...]] = (0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)

# The Celery instrumentation's task duration, under a name of its own (no convention has one)
_CELERY_TASK_RUNTIME: Final[str] = "flower.task.runtime.seconds"


def configure_telemetry(service_name: str) -> None:
    """Sends the traces and the metrics of the process to the OTLP endpoint, when telemetry is enabled.

    Call it in the process that runs, after the fork of a worker: the exporters send from a thread, which a fork does
    not copy.
    """
    if not app_settings.TELEMETRY_ENABLED:
        return

    # The SDK adds a `service.instance.id` of its own to each process: the forked workers never mix their series
    resource = Resource.create({SERVICE_NAME: service_name})

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracer_provider)

    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())],
        views=[
            *(
                View(instrument_name=name, aggregation=ExplicitBucketHistogramAggregation(_HTTP_DURATION_BUCKETS))
                for name in (HTTP_SERVER_REQUEST_DURATION, HTTP_CLIENT_REQUEST_DURATION)
            ),
            # Half of the series of a journey, for sizes that no alert or dashboard reads
            *(
                View(instrument_name=name, aggregation=DropAggregation())
                for name in (HTTP_SERVER_REQUEST_BODY_SIZE, HTTP_SERVER_RESPONSE_BODY_SIZE)
            ),
            # The task only: its other attribute, the host name of the worker, changes with every pod, its series too
            View(instrument_name=_CELERY_TASK_RUNTIME, attribute_keys={"task"}),
        ],
    )

    metrics.set_meter_provider(meter_provider)

    HTTPXClientInstrumentor().instrument(async_request_hook=drop_client_url_query)  # type: ignore[no-untyped-call]
    # Accepted risk: a task failing on a provider call records its exception, whose chained httpx error names the URL
    # with its query. Scrubbed by the collector of production (museflow-infra#9); telemetry is off by default until
    # then.
    CeleryInstrumentor().instrument()  # type: ignore[no-untyped-call]


def shutdown_telemetry() -> None:
    """Sends the spans and the measures still buffered: call it when the process ends, or its last ones are lost."""
    tracer_provider = trace.get_tracer_provider()
    if isinstance(tracer_provider, TracerProvider):
        tracer_provider.shutdown()

    meter_provider = metrics.get_meter_provider()
    if isinstance(meter_provider, MeterProvider):
        meter_provider.shutdown()


def drop_server_url_query(span: Span, scope: dict[str, Any]) -> None:
    """Drops the query string from the URL a span of a request to the API records: a search names artists."""
    _drop_url_query(span)


async def drop_client_url_query(span: Span, request: RequestInfo) -> None:
    """Drops the query string from the URL a span of a provider call records: a search names artists and tracks."""
    _drop_url_query(span)


def _drop_url_query(span: Span) -> None:
    # The listening tastes of the user never leave in a trace
    if not isinstance(span, SdkSpan) or not span.attributes:
        return

    attributes = span.attributes
    for attribute in _URL_ATTRIBUTES:
        if attribute in attributes:
            span.set_attribute(attribute, str(attributes[attribute]).split("?", 1)[0])

    if URL_QUERY in attributes:
        span.set_attribute(URL_QUERY, "")
