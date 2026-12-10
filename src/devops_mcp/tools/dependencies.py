from mcp.server import MCPServer

from devops_mcp.models import DependencyReport
from devops_mcp.services import dependency_service
from devops_mcp.services.context import ServiceContext
from devops_mcp.tools.common import READ_ONLY, tool_errors


def register_dependency_tools(server: MCPServer, context: ServiceContext) -> None:
    @server.tool(title="Inspect dependencies", annotations=READ_ONLY)
    def inspect_dependencies() -> DependencyReport:
        """Parse pyproject.toml and requirements*.txt into declared dependencies.

        Nothing is installed or resolved and no network access is made.
        """
        with tool_errors():
            return dependency_service.inspect_dependencies(context)
