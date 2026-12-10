from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

from devops_mcp.models import PytestRunResult
from devops_mcp.services import test_runner
from devops_mcp.services.context import ServiceContext
from devops_mcp.tools.common import EXECUTES_PROJECT_CODE, tool_errors


def register_testing_tools(server: MCPServer, context: ServiceContext) -> None:
    @server.tool(title="Run project tests (executes code)", annotations=EXECUTES_PROJECT_CODE)
    def run_project_tests(
        test_path: Annotated[
            str | None,
            Field(max_length=1024, description="Test file or directory relative to the root."),
        ] = None,
        timeout_seconds: Annotated[
            float | None, Field(gt=0, description="Capped by the server's maximum.")
        ] = None,
    ) -> PytestRunResult:
        """Run the project's pytest suite in a subprocess and return the outcome.

        This executes project code. Only pytest can be run; arbitrary commands are not
        accepted. The run has a timeout, a minimal environment, and truncated output.
        """
        with tool_errors():
            return test_runner.run_project_tests(context, test_path, timeout_seconds)
