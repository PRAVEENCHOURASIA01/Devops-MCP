import logging
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, TypeVar

import anyio
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from devops_mcp.client_config import CLIENT_NAMES, render_client_config
from devops_mcp.errors import DevOpsMCPError
from devops_mcp.ui.session import CallKind, DashboardSession

STATIC_DIR = Path(__file__).resolve().parent / "static"
CSRF_SLOT = "__DASHBOARD_TOKEN__"
CSRF_HEADER = "x-dashboard-token"
MAX_BODY_BYTES = 1_000_000
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'none'"
)
STARTUP_FAILURE = "Could not start the MCP server for this project. See the terminal log."
logger = logging.getLogger("devops_mcp.ui")
ModelT = TypeVar("ModelT", bound=BaseModel)


class ProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str | None = Field(default=None, min_length=1, max_length=4096)
    sample: bool = False


class CallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: CallKind
    target: str = Field(min_length=1, max_length=500)
    arguments: dict[str, Any] = Field(default_factory=dict)


def error_response(message: str, status_code: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status_code)


class LoopbackGuard(BaseHTTPMiddleware):
    """Reject requests that did not come from this dashboard page on this machine."""

    def __init__(self, app: Any, port: int, token: str) -> None:
        super().__init__(app)
        self.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.allowed_origins = {f"http://{host}" for host in self.allowed_hosts}
        self.token = token

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        rejection = self.reject(request)
        response = rejection if rejection is not None else await call_next(request)
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    def reject(self, request: Request) -> Response | None:
        if request.headers.get("host") not in self.allowed_hosts:
            return error_response("Invalid Host header.", 421)
        origin = request.headers.get("origin")
        if origin is not None and origin not in self.allowed_origins:
            return error_response("Cross-origin requests are not allowed.", 403)
        if not request.url.path.startswith("/api/"):
            return None
        supplied = request.headers.get(CSRF_HEADER, "")
        if not secrets.compare_digest(supplied.encode(), self.token.encode()):
            return error_response("Missing or invalid dashboard token.", 403)
        if request.method == "POST" and not request.headers.get("content-type", "").startswith(
            "application/json"
        ):
            return error_response("Requests must be JSON.", 415)
        return None


async def read_model(request: Request, model: type[ModelT]) -> ModelT:
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise ValueError("Request body is too large.")
    return model.model_validate_json(body or b"{}")


def session_of(request: Request) -> DashboardSession:
    session: DashboardSession = request.app.state.session
    return session


def json_endpoint(
    handler: Callable[[Request], Awaitable[Any]],
) -> Callable[[Request], Awaitable[Response]]:
    async def endpoint(request: Request) -> Response:
        try:
            return JSONResponse(await handler(request))
        except ValidationError as error:
            return error_response(f"Invalid request: {error.errors()[0]['msg']}", 400)
        except (DevOpsMCPError, ValueError) as error:
            return error_response(str(error), 400)

    return endpoint


def build_routes(token: str) -> list[Route | Mount]:
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    page = index_html.replace(CSRF_SLOT, token)

    async def index(_: Request) -> Response:
        return HTMLResponse(page)

    async def state(request: Request) -> Any:
        return await session_of(request).describe()

    async def open_project(request: Request) -> Any:
        payload = await read_model(request, ProjectRequest)
        session = session_of(request)
        if payload.sample == (payload.path is not None):
            raise ValueError("Send either a project path or sample=true.")
        try:
            if payload.path is not None:
                await session.open_project(payload.path)
            else:
                await session.open_sample()
        except DevOpsMCPError:
            raise
        except Exception as error:
            logger.exception("Opening a project from the dashboard failed")
            raise ValueError(STARTUP_FAILURE) from error
        return await session.describe()

    async def call(request: Request) -> Any:
        payload = await read_model(request, CallRequest)
        return await session_of(request).call(payload.kind, payload.target, payload.arguments)

    async def wire(request: Request) -> Any:
        after = int(request.query_params.get("after", "0") or 0)
        return {"messages": session_of(request).wire.since(after)}

    async def clear_wire(request: Request) -> Any:
        session_of(request).wire.clear()
        return {"cleared": True}

    async def client_config(request: Request) -> Any:
        client = request.query_params.get("client", "claude-desktop")
        session = session_of(request)
        if client not in CLIENT_NAMES:
            raise ValueError(f"Unknown client. Choose one of: {', '.join(CLIENT_NAMES)}.")
        if session.project is None:
            raise ValueError("Open a project first.")
        return {"client": client, "config": render_client_config(session.project.root, client)}

    return [
        Route("/", index),
        Route("/api/state", json_endpoint(state)),
        Route("/api/project", json_endpoint(open_project), methods=["POST"]),
        Route("/api/call", json_endpoint(call), methods=["POST"]),
        Route("/api/wire", json_endpoint(wire)),
        Route("/api/wire/clear", json_endpoint(clear_wire), methods=["POST"]),
        Route("/api/client-config", json_endpoint(client_config)),
        Mount("/static", StaticFiles(directory=STATIC_DIR), name="static"),
    ]


def create_dashboard_app(
    port: int,
    initial_project: str | None = None,
    token: str | None = None,
    python_executable: Path | None = None,
) -> Starlette:
    """Build the dashboard. With no project, it opens a disposable copy of the sample."""
    dashboard_token = token or secrets.token_urlsafe(32)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with anyio.create_task_group() as task_group:
            session = DashboardSession(task_group, python_executable)
            app.state.session = session
            try:
                if initial_project is None:
                    await session.open_sample()
                else:
                    await session.open_project(initial_project)
            except DevOpsMCPError as error:
                session.connection_error = str(error)
            except Exception:
                logger.exception("The dashboard could not open its first project")
                session.connection_error = STARTUP_FAILURE
            try:
                yield
            finally:
                await session.close()

    return Starlette(
        routes=build_routes(dashboard_token),
        middleware=[Middleware(LoopbackGuard, port=port, token=dashboard_token)],
        lifespan=lifespan,
    )
