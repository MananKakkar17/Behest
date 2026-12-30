import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.routing import Route

from app import mcp_server
from app.api import account, activity, auth, commands, connections, integrations, tasks, team, voice
from app.config import Settings, get_settings
from app.db import make_session_factory
from app.llm import GroqModel
from app.outbox import Worker
from app.pipeline import Pipeline
from app.security.client import client_ip
from app.security.middleware import SecurityMiddleware
from app.security.ratelimit import RateLimiter
from app.security.vault import Vault

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if app.state.settings.run_worker:
        app.state.worker.start()
    async with app.state.mcp_sessions.run():
        yield
    app.state.worker.stop()
    app.state.http.close()
    app.state.pipeline.close()


def hide_query(record: logging.LogRecord) -> bool:
    """Keeps what follows "?" out of the access log: Google sends a one-time code that way."""
    if isinstance(record.args, tuple) and len(record.args) == 5:
        client, method, path, version, status = record.args
        record.args = (client, method, str(path).partition("?")[0], version, status)
    return True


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
    logging.getLogger("uvicorn.access").addFilter(hide_query)
    app.state.settings = settings
    app.state.sessions = make_session_factory(settings.database_url)
    app.state.limiter = RateLimiter()
    app.state.model = GroqModel(settings)
    app.state.pipeline = Pipeline(settings.database_url)
    app.state.vault = Vault(settings.secrets_key.get_secret_value())
    app.state.http = httpx.Client()  # for the connected services; does not follow redirects
    app.state.worker = Worker(app)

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
    app.include_router(account.router)
    app.include_router(team.router)
    app.include_router(activity.router)
    app.include_router(commands.router)
    app.include_router(tasks.router)
    app.include_router(connections.router)
    app.include_router(integrations.router)
    app.include_router(voice.router)
    agent_endpoint, app.state.mcp_sessions = mcp_server.build(app)
    app.router.routes.append(Route(mcp_server.PATH, agent_endpoint, methods=["POST"]))
    return app
