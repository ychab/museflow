import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import FastAPI
from fastapi import Response
from fastapi import status
from starlette.middleware.cors import CORSMiddleware

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from museflow import __version__
from museflow.infrastructure.entrypoints.api.const import API_V1_PREFIX
from museflow.infrastructure.entrypoints.api.dependencies import get_session_factory
from museflow.infrastructure.entrypoints.api.errors import AUTHENTICATION_RESPONSES
from museflow.infrastructure.entrypoints.api.errors import PROBLEMS
from museflow.infrastructure.entrypoints.api.errors import VALIDATION_ERROR_RESPONSE
from museflow.infrastructure.entrypoints.api.errors import ProblemDetailsHandler
from museflow.infrastructure.entrypoints.api.middlewares import RequestIdMiddleware
from museflow.infrastructure.entrypoints.api.schemas import HealthCheckResponse
from museflow.infrastructure.entrypoints.api.v1.endpoints.blacklist import router as blacklist_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.jobs import router as job_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.llm_budgets import router as llm_budget_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.playback import router as playback_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.playlists import router as playlist_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.provider import router as provider_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.ratings import router as rating_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.stats import router as stats_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.taste_profiles import router as taste_profile_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.tracks import router as track_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.users import router as user_router
from museflow.infrastructure.entrypoints.wiring import Wiring
from museflow.infrastructure.observability.loggers.setup import configure_loggers
from museflow.infrastructure.observability.telemetry.setup import configure_telemetry
from museflow.infrastructure.observability.telemetry.setup import drop_server_url_query
from museflow.infrastructure.observability.telemetry.setup import shutdown_telemetry
from museflow.infrastructure.settings.app import app_settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    # At startup, not at import: importing the app, as the tests do, leaves their loggers alone
    configure_loggers(
        level=app_settings.LOG_LEVEL_API,
        third_party_level=app_settings.LOG_LEVEL_THIRD_PARTY,
        handlers=app_settings.LOG_HANDLERS_API,
    )

    configure_telemetry("museflow-api")

    # Opened in the server's event loop, in the process that serves (never before a fork).
    try:
        async with Wiring.open() as wiring:
            app.state.wiring = wiring
            yield
    finally:
        shutdown_telemetry()


app = FastAPI(
    title="Museflow API",
    version=__version__,
    lifespan=lifespan,
    debug=app_settings.DEBUG,
    # Without the schema's route, FastAPI serves neither Swagger nor ReDoc
    openapi_url="/openapi.json" if app_settings.API_DOCS_ENABLED else None,
    # The route's name as its operation ID: the name of the function a generated client calls
    generate_unique_id_function=lambda route: route.name,
)
ProblemDetailsHandler(PROBLEMS).register(app)

app.add_middleware(
    CORSMiddleware,
    # HttpUrl adds the root path, which the Origin header of a browser never has
    allow_origins=[str(origin).rstrip("/") for origin in app_settings.BACKEND_CORS_ALLOW_ORIGINS],
    allow_methods=app_settings.BACKEND_CORS_ALLOW_METHODS,
    allow_headers=app_settings.BACKEND_CORS_ALLOW_HEADERS,
    allow_credentials=app_settings.BACKEND_CORS_ALLOW_CREDENTIALS,
    expose_headers=app_settings.BACKEND_CORS_EXPOSE_HEADERS,
    max_age=app_settings.BACKEND_CORS_MAX_AGE,
)
# Added last, so outside the CORS middleware: its answers to a preflight carry an ID too
app.add_middleware(RequestIdMiddleware)

# Declared on the routes without a parameter too: no client tells this 422 apart from their 401
api_v1_router = APIRouter(responses={status.HTTP_422_UNPROCESSABLE_CONTENT: VALIDATION_ERROR_RESPONSE})
# Static prefixes first: "/{provider}" would otherwise shadow any of their "/connect" routes.
# Every route but the users' needs a login: those declare their own answers
authenticated_router = APIRouter(responses=AUTHENTICATION_RESPONSES)
authenticated_router.include_router(playlist_router, prefix="/playlists", tags=["playlists"])
authenticated_router.include_router(job_router, prefix="/jobs", tags=["jobs"])
authenticated_router.include_router(track_router, prefix="/tracks", tags=["tracks"])
authenticated_router.include_router(rating_router, prefix="/tracks", tags=["track ratings"])
authenticated_router.include_router(playback_router, prefix="/playback", tags=["playback"])
authenticated_router.include_router(blacklist_router, prefix="/blacklist", tags=["blacklist"])
authenticated_router.include_router(taste_profile_router, prefix="/taste-profiles", tags=["taste profiles"])
authenticated_router.include_router(stats_router, prefix="/stats", tags=["stats"])
authenticated_router.include_router(llm_budget_router, prefix="/llm-budgets", tags=["llm budgets"])
authenticated_router.include_router(provider_router, prefix="/{provider}", tags=["provider"])

api_v1_router.include_router(user_router, prefix="/users", tags=["users"])
api_v1_router.include_router(authenticated_router)

app.include_router(api_v1_router, prefix=API_V1_PREFIX)

# At import: the middleware stack is built at the first call, the lifespan's. Its spans and measures record nothing
# until the lifespan configures telemetry, if enabled. The health check, polled every few seconds, would drown the
# traces: its path only, anchored, since the pattern also reads the Host a client sends. Nor a span per chunk of a body
# read or sent: an archive upload made a hundred of them.
FastAPIInstrumentor.instrument_app(
    app,
    excluded_urls=r"^https?://[^/]+/health$",
    server_request_hook=drop_server_url_query,
    exclude_spans=["receive", "send"],
)


# For the probes of the stack (compose, the proxy), not a route of the API's clients: out of its contract
@app.get("/health", name="health_check", include_in_schema=False)
async def health_check(
    response: Response,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> HealthCheckResponse:
    """Whether the API is up and reaches its database."""
    # A raw session, the health check's only: everything else goes through the unit of work.
    try:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))
    except Exception as e:
        # A 503, read as a failure by the container checks; one line, as it repeats at every check of an outage
        logger.warning(f"Health check failed, the database is unreachable: {e}")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthCheckResponse(status="unhealthy", database="unavailable")
    else:
        return HealthCheckResponse(status="healthy", database="connected")
