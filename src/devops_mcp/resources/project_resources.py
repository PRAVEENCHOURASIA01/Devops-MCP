import json

from mcp.server import MCPServer

from devops_mcp.services.context import ServiceContext
from devops_mcp.services.filesystem import summarize_project
from devops_mcp.services.health import build_health_report
from devops_mcp.tools.common import resource_errors

JSON_MIME_TYPE = "application/json"


def describe_configuration(context: ServiceContext) -> dict[str, object]:
    settings = context.settings
    limits = settings.model_dump(
        exclude={
            "project_root",
            "python_executable",
            "excluded_dir_patterns",
            "blocked_path_patterns",
        }
    )
    return {
        "project_name": context.guard.root.name,
        "python_executable_name": settings.python_executable.name,
        "limits": limits,
        "excluded_dir_patterns": sorted(settings.excluded_dir_patterns),
        "blocked_path_patterns": sorted(settings.blocked_path_patterns),
        "allowed_executables": ["git", "python -m pytest"],
        "network_access": False,
        "writes_files": False,
    }


def register_resources(server: MCPServer, context: ServiceContext) -> None:
    @server.resource(
        "project://overview",
        name="project_overview",
        title="Project overview",
        description="File and directory counts, languages, and skipped paths.",
        mime_type=JSON_MIME_TYPE,
    )
    def project_overview() -> str:
        with resource_errors():
            return summarize_project(context).model_dump_json(indent=2)

    @server.resource(
        "project://health",
        name="project_health",
        title="Project health",
        description="Health report without running tests. Use the tool to include tests.",
        mime_type=JSON_MIME_TYPE,
    )
    def project_health() -> str:
        with resource_errors():
            return build_health_report(context, include_tests=False).model_dump_json(indent=2)

    @server.resource(
        "project://config",
        name="server_configuration",
        title="Server security configuration",
        description="Active limits, exclusions, and execution policy of this server.",
        mime_type=JSON_MIME_TYPE,
    )
    def server_configuration() -> str:
        return json.dumps(describe_configuration(context), indent=2)
