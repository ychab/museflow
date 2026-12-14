from typing import Any
from typing import Final

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.celery import CeleryInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.httpx import RequestInfo
from opentelemetry.sdk.resources import SERVICE_NAME
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Span as SdkSpan
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.semconv._incubating.attributes.http_attributes import HTTP_TARGET
from opentelemetry.semconv._incubating.attributes.http_attributes import HTTP_URL
from opentelemetry.semconv.attributes.url_attributes import URL_FULL
from opentelemetry.semconv.attributes.url_attributes import URL_QUERY
from opentelemetry.trace import Span

from museflow.infrastructure.config.settings.app import app_settings

# The attributes a span of a request records its URL in, under the old or the stable conventions, as
# OTEL_SEMCONV_STABILITY_OPT_IN picks
_URL_ATTRIBUTES: Final[tuple[str, ...]] = (HTTP_URL, URL_FULL, HTTP_TARGET)


def configure_tracing(service_name: str) -> None:
    """Sends the traces of the process to the OTLP endpoint, when tracing is enabled.

    Call it in the process that runs, after the fork of a worker: the exporter sends from a thread, which a fork does
    not copy.
    """
    if not app_settings.TRACING_ENABLED:
        return

    provider = TracerProvider(resource=Resource.create({SERVICE_NAME: service_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)

    HTTPXClientInstrumentor().instrument(async_request_hook=drop_client_url_query)  # type: ignore[no-untyped-call]
    # Accepted risk: a task failing on a provider call records its exception, whose chained httpx error names the URL
    # with its query. Scrubbed by the collector of production (museflow-infra#9); tracing is off by default until then.
    CeleryInstrumentor().instrument()  # type: ignore[no-untyped-call]


def shutdown_tracing() -> None:
    """Sends the spans still buffered: call it when the process ends, or its last spans are lost."""
    provider = trace.get_tracer_provider()
    if isinstance(provider, TracerProvider):
        provider.shutdown()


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
