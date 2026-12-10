import socket
import webbrowser
from collections.abc import Callable

import anyio
import uvicorn

from devops_mcp.config import load_settings
from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.ui.app import create_dashboard_app

LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8765
PORT_ATTEMPTS = 20


def print_now(text: str) -> None:
    print(text, flush=True)


def find_free_port(preferred: int, attempts: int = PORT_ATTEMPTS) -> int:
    for port in range(preferred, preferred + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((LOOPBACK, port))
            except OSError:
                continue
            return port
    raise DevOpsMCPError(
        ErrorCode.INVALID_CONFIGURATION,
        f"No free port between {preferred} and {preferred + attempts - 1}. Pass --port.",
    )


async def serve_dashboard(
    server: uvicorn.Server, url: str, open_browser: bool, write: Callable[[str], None]
) -> None:
    async def announce() -> None:
        while not server.started:
            await anyio.sleep(0.05)
        write(f"DevOps MCP dashboard: {url}")
        write("Keep this window open while you use the dashboard. Press Ctrl+C to stop it.")
        if open_browser:
            webbrowser.open(url)

    async with anyio.create_task_group() as task_group:
        task_group.start_soon(announce)
        await server.serve()
        task_group.cancel_scope.cancel()


def run_dashboard(
    project_root: str | None,
    port: int = DEFAULT_PORT,
    open_browser: bool = True,
    write: Callable[[str], None] = print_now,
) -> int:
    """Serve the dashboard on loopback. Without a project root it opens the sample project."""
    try:
        if project_root is not None:
            project_root = str(load_settings(project_root).project_root)
        chosen_port = find_free_port(port)
    except DevOpsMCPError as error:
        write(f"devops-mcp: {error}")
        return 2
    app = create_dashboard_app(port=chosen_port, initial_project=project_root)
    config = uvicorn.Config(app, host=LOOPBACK, port=chosen_port, log_level="warning")
    url = f"http://{LOOPBACK}:{chosen_port}/"
    anyio.run(serve_dashboard, uvicorn.Server(config), url, open_browser, write)
    return 0
