import io
import logging
import zipfile
from collections.abc import Callable
from collections.abc import Iterable
from datetime import UTC
from datetime import datetime

import pytest
from opentelemetry import metrics
from opentelemetry.sdk.metrics import Counter
from opentelemetry.sdk.metrics import Histogram
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import AggregationTemporality
from opentelemetry.sdk.metrics.export import DataPointT
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from time_machine import TimeMachineFixture

from tests import ASSETS_DIR

# Reads the points of our own metrics recorded since the last read, by metric name
type MetricsCollector = Callable[[], dict[str, list[DataPointT]]]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--slow",
        action="store_true",
        default=False,
        help="run slow tests",
    )
    parser.addoption(
        "--spotify-refresh-token",
        action="store",
        default=None,
        help="A valid Spotify Refresh Token to run live API tests.",
    )
    parser.addoption(
        "--s3-live",
        action="store_true",
        default=False,
        help="Run live tests on the real bucket of .env (requires the S3_ settings).",
    )
    parser.addoption(
        "--openrouter-live",
        action="store_true",
        default=False,
        help="Run live OpenRouter API tests (requires OPENROUTER_API_KEY).",
    )
    parser.addoption(
        "--openrouter-eval",
        action="store_true",
        default=False,
        help="Score the answers of the configured models (requires OPENROUTER_API_KEY).",
    )
    parser.addoption(
        "--eval-runs",
        type=int,
        default=5,
        help="How many times an eval calls the model, each a paid call: the scores of a single run prove little.",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "slow: mark test as slow (not executed by default)")
    config.addinivalue_line("markers", "spotify_live: mark test as requiring live Spotify API access")
    config.addinivalue_line("markers", "s3_live: mark test as requiring the real bucket of .env")
    config.addinivalue_line("markers", "openrouter_live: mark test as requiring live OpenRouter API access")
    config.addinivalue_line("markers", "openrouter_eval: mark test as scoring the answers of a real model")
    config.addinivalue_line(
        "markers",
        "wiremock(*servers): test uses one or more WireMock servers ('spotify', 'openrouter') — "
        "groups tests by server set so each group runs serially on a single xdist worker",
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # Create skip markers.
    skip_slow = pytest.mark.skip(reason="need --slow option to run")
    skip_spotify = pytest.mark.skip(reason="need --spotify-refresh-token option to run")

    wiremock_server_groups = get_wiremock_server_groups(items)

    # Automatically skip marked tests if the corresponding parse option is missing.
    # Group WireMock tests onto a single xdist worker so stub resets don't race.
    for item in items:
        if item.get_closest_marker("slow") and not config.getoption("--slow"):
            item.add_marker(skip_slow)

        if item.get_closest_marker("spotify_live") and not config.getoption("--spotify-refresh-token"):
            item.add_marker(skip_spotify)

        if item.get_closest_marker("s3_live") and not config.getoption("--s3-live"):
            item.add_marker(pytest.mark.skip(reason="need --s3-live option to run"))

        if item.get_closest_marker("openrouter_live") and not config.getoption("--openrouter-live"):
            item.add_marker(pytest.mark.skip(reason="need --openrouter-live option to run"))

        if item.get_closest_marker("openrouter_eval") and not config.getoption("--openrouter-eval"):
            item.add_marker(pytest.mark.skip(reason="need --openrouter-eval option to run"))

        if group_name := get_wiremock_group_name(item, wiremock_server_groups):
            item.add_marker(pytest.mark.xdist_group(group_name))


@pytest.fixture(scope="session", autouse=True)
def anyio_backend() -> str:
    """
    Configure anyio backend for all async tests.
    @see https://anyio.readthedocs.io/en/stable/testing.html#using-async-fixtures-with-higher-scopes
    """
    return "asyncio"


@pytest.fixture(scope="session", autouse=True)
def configure_logging() -> Iterable[None]:
    """Configure logging for ALL tests before anything else"""
    from museflow.infrastructure.observability.loggers.setup import configure_loggers

    # Configure with test-friendly settings
    configure_loggers(level="DEBUG", third_party_level="WARNING", handlers=["null"], propagate=True)

    yield

    logging.shutdown()


@pytest.fixture(scope="session")
def metric_reader() -> InMemoryMetricReader:
    """Set for the whole test process: OpenTelemetry takes one global meter provider, once."""
    # Each read gives what was recorded since the last one, not since the start of the process
    reader = InMemoryMetricReader(
        preferred_temporality={Counter: AggregationTemporality.DELTA, Histogram: AggregationTemporality.DELTA}
    )
    metrics.set_meter_provider(MeterProvider(metric_readers=[reader]))
    return reader


@pytest.fixture
def collect_metrics(metric_reader: InMemoryMetricReader) -> MetricsCollector:
    def collect() -> dict[str, list[DataPointT]]:
        metrics_data = metric_reader.get_metrics_data()
        if metrics_data is None:
            return {}

        return {
            metric.name: list(metric.data.data_points)
            for resource_metrics in metrics_data.resource_metrics
            for scope_metrics in resource_metrics.scope_metrics
            if scope_metrics.scope.name == "museflow"
            for metric in scope_metrics.metrics
        }

    # What the tests before this one recorded
    collect()
    return collect


@pytest.fixture
def frozen_time(time_machine: TimeMachineFixture) -> datetime:
    fixed_dt = datetime(2026, 1, 1, tzinfo=UTC)
    time_machine.move_to(fixed_dt, tick=False)
    return fixed_dt


@pytest.fixture
def zip_archive(request: pytest.FixtureRequest) -> bytes:
    """A zip archive of the entries `request.param` gives (name → content); by default, the sample streaming history
    files in a folder, as Spotify delivers them."""
    entries: dict[str, bytes] = getattr(request, "param", None) or {
        f"Spotify Extended Streaming History/{path.name}": path.read_bytes()
        for path in sorted((ASSETS_DIR / "history" / "spotify" / "samples").iterdir())
    }

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)

    return buffer.getvalue()


def get_wiremock_server_groups(items: list[pytest.Item]) -> dict[str, set[str]]:
    """Map each WireMock server name to the full set of servers it must share an xdist group with.

    Tests are marked `@pytest.mark.wiremock(*servers)`. Two servers must end up in the same
    xdist group if any single test uses both (e.g. `wiremock("openrouter", "spotify")`) — and that
    requirement is transitive: if test A uses only "spotify" and test B uses "openrouter" and
    "spotify", then A and B must share a group too, even though A never mentions "openrouter".
    Without this, two tests could run concurrently on different xdist workers while hitting the
    same physical WireMock instance, racing on stub mappings (a one-off override stub created by
    one test can be matched by a request from another test before it's torn down).

    Computed via union-find: each test's marker args union their servers into one group.
    """
    parent: dict[str, str] = {}

    def find(server: str) -> str:
        parent.setdefault(server, server)

        while parent[server] != server:
            parent[server] = parent[parent[server]]
            server = parent[server]

        return server

    def union(server_a: str, server_b: str) -> None:
        root_a, root_b = find(server_a), find(server_b)
        if root_a != root_b:
            parent[root_a] = root_b

    for item in items:
        if marker := item.get_closest_marker("wiremock"):
            servers = sorted(set(marker.args))
            find(servers[0])  # registers a server only ever used alone

            for server in servers[1:]:
                union(servers[0], server)

    components: dict[str, set[str]] = {}

    for server in parent:
        components.setdefault(find(server), set()).add(server)

    return {server: members for members in components.values() for server in members}


def get_wiremock_group_name(item: pytest.Item, wiremock_server_groups: dict[str, set[str]]) -> str | None:
    marker = item.get_closest_marker("wiremock")
    if not marker:
        return None
    return "wiremock-" + "-".join(sorted(wiremock_server_groups[next(iter(set(marker.args)))]))
