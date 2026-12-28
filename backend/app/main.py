import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import activity, auth, commands, team
from app.config import Settings, get_settings
from app.db import make_session_factory
from app.llm import GroqModel
from app.pipeline import Pipeline
from app.security.client import client_ip
from app.security.middleware import SecurityMiddleware
from app.security.ratelimit import RateLimiter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    app.state.pipeline.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    docs = not settings.is_production
    app = FastAPI(
        title="Behest API",
        docs_url="/api/docs" if docs else None,
        openapi_url="/api/openapi.json" if docs else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.sessions = make_session_factory(settings.database_url)
    app.state.limiter = RateLimiter()
    app.state.model = GroqModel(settings)
    app.state.pipeline = Pipeline(settings.database_url)

    @app.middleware("http")
    async def overall_limit(request: Request, call_next):
        if request.url.path != "/api/health":
            try:
                app.state.limiter.check(f"api:{client_ip(request)}", 120, 60)
            except HTTPException as exc:  # raised outside a route, so turned into a reply here
                return JSONResponse({"detail": exc.detail}, exc.status_code, headers=exc.headers)
        return await call_next(request)

    app.add_middleware(SecurityMiddleware, settings=settings)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError):
        # The default reply repeats what was sent, which would echo passwords back.
        problems = [
            {"field": str(e["loc"][-1]), "message": e["msg"].removeprefix("Value error, ")}
            for e in exc.errors()
        ]
        return JSONResponse({"detail": problems}, 422)

    @app.head("/api/health", include_in_schema=False)  # uptime monitors use HEAD
    @app.get("/api/health")
    def health():
        with app.state.sessions() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(team.router)
    app.include_router(activity.router)
    app.include_router(commands.router)
    return app
