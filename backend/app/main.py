import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
from starlette.responses import JSONResponse

from app.agent.config import AgentSettings
from app.agent.middleware import CHAT_PATH, ApiSecurityHeaders, ChatBodyLimit, PublicAnalyticsLimit
from app.agent.runtime import AgentRuntime
from app.config import Settings
from app.retail.database import retail_engine
from app.routes.agent import router as ai_router
from app.routes.analytics import router as analytics_router
from app.routes.health import router as health_router


def create_app(settings: Settings | None = None, agent_settings: AgentSettings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    logging.basicConfig(level=settings.log_level)
    docs_url = None if settings.app_env == "production" else "/docs"
    engine = retail_engine(settings)
    try:
        ai = AgentRuntime(agent_settings or AgentSettings(), engine, settings)
    except ValidationError:
        ai = AgentRuntime(AgentSettings.model_construct(), engine, settings)
        ai.status.state = "misconfigured"

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            await ai.close()
            engine.dispose()

    app = FastAPI(title="InsightForge AI", version="0.5.0", docs_url=docs_url, redoc_url=None,
                  openapi_url=None if settings.app_env == "production" else "/openapi.json", lifespan=lifespan)
    app.state.settings = settings
    app.state.analytics_engine = engine
    app.state.ai = ai
    app.add_middleware(ChatBodyLimit, public_demo=settings.public_demo)
    if settings.public_demo:
        app.add_middleware(PublicAnalyticsLimit, requests_per_minute=settings.demo_analytics_requests_per_minute,
                           max_concurrent=settings.demo_analytics_max_concurrent)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        if request.url.path.rstrip("/") == CHAT_PATH:
            return JSONResponse({"detail": "Invalid chat question, history, dates, or filters."}, status_code=422)
        return await request_validation_exception_handler(request, error)

    if settings.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allowed_origins,
            allow_methods=["GET", "POST"],
            expose_headers=["Retry-After"],
        )
    if settings.app_env == "production":
        app.add_middleware(ApiSecurityHeaders)

    app.include_router(health_router, prefix="/api/v1")
    app.include_router(analytics_router, prefix="/api/v1")
    app.include_router(ai_router, prefix="/api/v1")
    return app
