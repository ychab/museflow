import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from museflow import __version__
from museflow.infrastructure.config.loggers.setup import configure_loggers
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.config.tracing import configure_tracing
from museflow.infrastructure.config.tracing import drop_server_url_query
from museflow.infrastructure.config.tracing import shutdown_tracing
from museflow.infrastructure.entrypoints.api.const import API_V1_PREFIX
from museflow.infrastructure.entrypoints.api.dependencies import get_session_factory
from museflow.infrastructure.entrypoints.api.errors import PROBLEMS
from museflow.infrastructure.entrypoints.api.errors import ProblemDetailsHandler
from museflow.infrastructure.entrypoints.api.schemas import HealthCheckResponse
from museflow.infrastructure.entrypoints.api.v1.endpoints.blacklist import router as blacklist_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.jobs import router as job_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.playlists import router as playlist_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.provider import router as provider_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.ratings import router as rating_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.stats import router as stats_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.taste_profiles import router as taste_profile_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.tracks import router as track_router
from museflow.infrastructure.entrypoints.api.v1.endpoints.users import router as user_router
from museflow.infrastructure.entrypoints.wiring import Wiring

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    # Only load configuration loggers at bootstrap, not at import (testing conflicts).
    configure_loggers(
        level=app_settings.LOG_LEVEL_API,
        third_party_level=app_settings.LOG_LEVEL_THIRD_PARTY,
        handlers=app_settings.LOG_HANDLERS_API,
    )

    configure_tracing("museflow-api")

    # Opened in the server's event loop, in the process that serves (never before a fork).
    try:
        async with Wiring.open() as wiring:
            app.state.wiring = wiring
            yield
    finally:
        shutdown_tracing()


app = FastAPI(
    title="Museflow API",
    version=__version__,
    lifespan=lifespan,
    debug=app_settings.DEBUG,
)
ProblemDetailsHandler(PROBLEMS).register(app)

# CORS middleware must be added at the top of the list to prevent any side effect.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[str(origin) for origin in app_settings.BACKEND_CORS_ALLOW_ORIGINS],
    allow_methods=app_settings.BACKEND_CORS_ALLOW_METHODS,
    allow_headers=app_settings.BACKEND_CORS_ALLOW_HEADERS,
    allow_credentials=app_settings.BACKEND_CORS_ALLOW_CREDENTIALS,
    expose_headers=app_settings.BACKEND_CORS_EXPOSE_HEADERS,
    max_age=app_settings.BACKEND_CORS_MAX_AGE,
)

api_v1_router = APIRouter()
# Static prefixes first: "/{provider}" would otherwise shadow any of their "/connect" routes.
api_v1_router.include_router(user_router, prefix="/users", tags=["users"])
api_v1_router.include_router(playlist_router, prefix="/playlists", tags=["playlists"])
api_v1_router.include_router(job_router, prefix="/jobs", tags=["jobs"])
api_v1_router.include_router(track_router, prefix="/tracks", tags=["tracks"])
api_v1_router.include_router(rating_router, prefix="/tracks", tags=["track ratings"])
api_v1_router.include_router(blacklist_router, prefix="/blacklist", tags=["blacklist"])
api_v1_router.include_router(taste_profile_router, prefix="/taste-profiles", tags=["taste profiles"])
api_v1_router.include_router(stats_router, prefix="/stats", tags=["stats"])
api_v1_router.include_router(provider_router, prefix="/{provider}", tags=["provider"])

app.include_router(api_v1_router, prefix=API_V1_PREFIX)

# At import: the middleware stack is built at the first call, the lifespan's. Its spans record nothing until the
# lifespan configures tracing, if enabled. The health check, polled every few seconds, would drown the traces: its
# path only, anchored, since the pattern also reads the Host a client sends. Nor a span per chunk of a body read or
# sent: an archive upload made a hundred of them.
FastAPIInstrumentor.instrument_app(
    app,
    excluded_urls=r"^https?://[^/]+/health$",
    server_request_hook=drop_server_url_query,
    exclude_spans=["receive", "send"],
)


@app.get("/health", name="health_check", tags=["health"])
async def health_check(
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> HealthCheckResponse:
    """Health check endpoint to verify application and database status."""
    # A raw session, the health check's only: everything else goes through the unit of work.
    try:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Health Check Failed")
        return HealthCheckResponse(status="unhealthy", database="unavailable")
    else:
        return HealthCheckResponse(status="healthy", database="connected")
