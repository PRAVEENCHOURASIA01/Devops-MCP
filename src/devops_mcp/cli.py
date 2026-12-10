import argparse
import logging
import sys

from devops_mcp import __version__
from devops_mcp.client_config import CLIENT_NAMES, render_client_config
from devops_mcp.config import ServerSettings, load_settings
from devops_mcp.demo import run_demo
from devops_mcp.errors import DevOpsMCPError
from devops_mcp.server import LOG_LEVELS, create_server
from devops_mcp.ui.runner import DEFAULT_PORT, run_dashboard

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
PROJECT_ROOT_HELP = "Project directory to expose. Defaults to DEVOPS_MCP_PROJECT_ROOT."
logger = logging.getLogger("devops_mcp")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="devops-mcp", description="Local-first MCP server for developer environments."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run the MCP server.")
    serve.add_argument("--project-root", help=PROJECT_ROOT_HELP)
    serve.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    serve.add_argument("--host", default="127.0.0.1", help="Loopback address for HTTP mode.")
    serve.add_argument("--port", type=int, default=8000, help="Port for HTTP mode.")
    serve.add_argument("--log-level", choices=LOG_LEVELS, default="INFO")
    demo = commands.add_parser("demo", help="Run a scripted MCP session against the sample.")
    demo.add_argument("--keep", action="store_true", help="Keep the demo project afterwards.")
    client_config = commands.add_parser(
        "client-config", help="Print configuration for an MCP host application."
    )
    client_config.add_argument("--project-root", help=PROJECT_ROOT_HELP)
    client_config.add_argument("--client", choices=CLIENT_NAMES, default="claude-desktop")
    ui = commands.add_parser("ui", help="Open the local web dashboard in a browser.")
    ui.add_argument("--project-root", help="Project to open. Defaults to a sample project copy.")
    ui.add_argument("--port", type=int, default=DEFAULT_PORT, help="First loopback port to try.")
    ui.add_argument("--no-browser", action="store_true", help="Do not open a browser window.")
    return parser


def settings_or_exit(project_root: str | None) -> ServerSettings | None:
    try:
        return load_settings(project_root)
    except DevOpsMCPError as error:
        print(f"devops-mcp: {error}", file=sys.stderr)
        return None


def serve(arguments: argparse.Namespace) -> int:
    if arguments.transport == "streamable-http" and arguments.host not in LOOPBACK_HOSTS:
        print(
            "devops-mcp: HTTP mode has no authentication and only binds to loopback addresses.",
            file=sys.stderr,
        )
        return 2
    settings = settings_or_exit(arguments.project_root)
    if settings is None:
        return 2
    logging.getLogger().setLevel(arguments.log_level)
    server = create_server(settings, log_level=arguments.log_level)
    logger.info("Exposing project %s over %s", settings.project_root, arguments.transport)
    if arguments.transport == "stdio":
        server.run("stdio")
        return 0
    server.run("streamable-http", host=arguments.host, port=arguments.port)
    return 0


def print_client_config(arguments: argparse.Namespace) -> int:
    settings = settings_or_exit(arguments.project_root)
    if settings is None:
        return 2
    print(render_client_config(settings.project_root, arguments.client))
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    arguments = build_parser().parse_args(argv)
    if arguments.command == "demo":
        return run_demo(keep=arguments.keep)
    if arguments.command == "client-config":
        return print_client_config(arguments)
    if arguments.command == "ui":
        return run_dashboard(
            arguments.project_root, port=arguments.port, open_browser=not arguments.no_browser
        )
    return serve(arguments)
