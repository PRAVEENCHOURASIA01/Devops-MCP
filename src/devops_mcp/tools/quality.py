from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

from devops_mcp.models import HealthReport, QualityReport
from devops_mcp.services import health, quality_analyzer
from devops_mcp.services.context import ServiceContext
from devops_mcp.tools.common import EXECUTES_PROJECT_CODE, READ_ONLY, tool_errors


def register_quality_tools(server: MCPServer, context: ServiceContext) -> None:
    @server.tool(title="Analyze project quality", annotations=READ_ONLY)
    def analyze_project_quality() -> QualityReport:
        """Run heuristic checks for README, tests, dependencies, lint, CI, and similar files.

        Each finding has a severity, explanation, recommendation, and evidence.
        This is not a security audit.
        """
        with tool_errors():
            return quality_analyzer.analyze_project_quality(context)

    @server.tool(title="Generate project health report", annotations=EXECUTES_PROJECT_CODE)
    def generate_project_health_report(
        include_tests: Annotated[
            bool, Field(description="Also run pytest. This executes project code.")
        ] = False,
    ) -> HealthReport:
        """Combine structure, Git, dependency, quality, and optional test results.

        Sections that cannot be produced are listed as unavailable with a reason.
        Observed facts are kept separate from heuristic recommendations.
        """
        with tool_errors():
            return health.build_health_report(context, include_tests=include_tests)
