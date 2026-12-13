import json
import logging
from pathlib import Path
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .db import Problem, Settings, database
from .routers import accounts, admin, orders

LOG = logging.getLogger("uvicorn.error")
MAX_BODY = 6 * 1024 * 1024


class LimitBody:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        limit = MAX_BODY if headers.get(b"content-type", b"").startswith(b"multipart/form-data") else 64 * 1024
        size = headers.get(b"content-length", b"0")
        if not size.isdigit() or len(size) > 10 or int(size) > limit:
            await JSONResponse({"detail": "Слишком большой запрос"}, status_code=413)(scope, receive, send)
            return
        total = 0

        async def bounded_receive():
            nonlocal total
            message = await receive()
            total += len(message.get("body", b""))
            if total > limit:
                raise Problem(413, "Слишком большой запрос")
            return message

        await self.app(scope, bounded_receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="WorkHub")
    app.state.settings = settings or Settings()
    app.state.db = database(app.state.settings)
    app.add_middleware(LimitBody)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

    @app.exception_handler(Problem)
    async def handle_problem(request: Request, error: Problem) -> JSONResponse:
        return JSONResponse({"detail": error.message}, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, error: RequestValidationError) -> JSONResponse:
        fields = [str(issue["loc"][-1]) for issue in error.errors() if issue.get("loc")]
        return JSONResponse({"detail": "Проверьте введённые данные", "fields": fields}, status_code=422)

    @app.middleware("http")
    async def secure_response(request: Request, call_next):
        started = perf_counter()
        result = await call_next(request)
        result.headers["X-Content-Type-Options"] = "nosniff"
        result.headers["Referrer-Policy"] = "no-referrer"
        result.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api") or request.url.path in ("/", "/join"):
            result.headers["Cache-Control"] = "no-store"
            result.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            )
        route = request.scope.get("route")
        if request.url.path.startswith("/api") and route is not None:
            LOG.info(json.dumps({"method": request.method, "route": getattr(route, "path", "/api"),
                                 "status": result.status_code, "ms": round((perf_counter() - started) * 1000, 1)}))
        return result

    app.include_router(accounts.router)
    app.include_router(orders.router)
    app.include_router(admin.router)
    return app

