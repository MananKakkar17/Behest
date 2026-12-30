"""One outer layer that every request passes through: size limit, origin check, safe errors, headers."""

import logging
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from app.audio import MAX_BYTES
from app.config import Settings

log = logging.getLogger("behest.http")

MAX_BODY_BYTES = 64 * 1024
LARGER_BODIES = {"/api/transcriptions": MAX_BYTES}  # a voice recording
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=(self)",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "Cache-Control": "no-store",
}


class SecurityMiddleware:
    def __init__(self, app, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        headers = Headers(scope=scope)
        request_id = uuid.uuid4().hex[:12]
        docs = not self.settings.is_production and scope["path"].startswith(("/api/docs", "/api/openapi"))
        started = False

        async def send_wrapper(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                out = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    if not (docs and name == "Content-Security-Policy"):
                        out[name] = value
                out["X-Request-ID"] = request_id
            await send(message)

        async def refuse(status: int, detail: str):
            body = {"detail": detail, "request_id": request_id}
            await JSONResponse(body, status)(scope, receive, send_wrapper)

        # Browsers always send Origin on POST, PATCH and DELETE, so anything else is refused. The one
        # exception is the MCP address: assistants are not browsers, and it takes a token, never cookies.
        origin = headers.get("origin")
        agent = scope["path"] == "/api/mcp" and origin is None
        if scope["method"] not in SAFE_METHODS and origin != self.settings.app_origin and not agent:
            log.warning("origin_refused path=%s request_id=%s", scope["path"], request_id)
            return await refuse(403, "Request origin not allowed")

        limit = LARGER_BODIES.get(scope["path"], MAX_BODY_BYTES)
        length = headers.get("content-length", "0")
        if not length.isdigit() or int(length) > limit:
            return await refuse(413, "Request too large")

        # Read the whole body first, so a body with no declared length is capped too.
        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > limit:
                return await refuse(413, "Request too large")

        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        try:
            await self.app(scope, replay, send_wrapper)
        except Exception:
            # Details go to the server log only; the caller gets an id to report.
            log.exception("unhandled_error request_id=%s", request_id)
            if not started:
                await refuse(500, "Something went wrong")
