import argparse
import logging
import sys

from devops_mcp import __version__
from devops_mcp.config import load_settings
from devops_mcp.errors import DevOpsMCPError
from devops_mcp.server import create_server

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
logger = logging.getLogger("devops_mcp")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="devops-mcp", description="Local-first MCP server for developer environments."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run the MCP server.")
    serve.add_argument(
        "--project-root",
        help="Project directory to expose. Defaults to DEVOPS_MCP_PROJECT_ROOT.",
    )
    serve.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    serve.add_argument("--host", default="127.0.0.1", help="Loopback address for HTTP mode.")
    serve.add_argument("--port", type=int, default=8000, help="Port for HTTP mode.")
    return parser


def serve(arguments: argparse.Namespace) -> int:
    if arguments.transport == "streamable-http" and arguments.host not in LOOPBACK_HOSTS:
        print(
            "devops-mcp: HTTP mode has no authentication and only binds to loopback addresses.",
            file=sys.stderr,
        )
        return 2
    try:
        settings = load_settings(arguments.project_root)
    except DevOpsMCPError as error:
        print(f"devops-mcp: {error}", file=sys.stderr)
        return 2
    server = create_server(settings)
    logger.info("Exposing project %s over %s", settings.project_root, arguments.transport)
    if arguments.transport == "stdio":
        server.run("stdio")
        return 0
    server.run("streamable-http", host=arguments.host, port=arguments.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    arguments = build_parser().parse_args(argv)
    return serve(arguments)
