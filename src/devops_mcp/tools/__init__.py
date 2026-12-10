from mcp.server import MCPServer

from devops_mcp.services.context import ServiceContext
from devops_mcp.tools.dependencies import register_dependency_tools
from devops_mcp.tools.git import register_git_tools
from devops_mcp.tools.project import register_project_tools
from devops_mcp.tools.quality import register_quality_tools
from devops_mcp.tools.testing import register_testing_tools


def register_tools(server: MCPServer, context: ServiceContext) -> None:
    register_project_tools(server, context)
    register_git_tools(server, context)
    register_testing_tools(server, context)
    register_dependency_tools(server, context)
    register_quality_tools(server, context)
