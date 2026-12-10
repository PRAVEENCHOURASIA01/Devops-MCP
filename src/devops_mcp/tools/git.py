from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

from devops_mcp.models import CommitHistory, GitDiff, GitStatus
from devops_mcp.services import git_service
from devops_mcp.services.context import ServiceContext
from devops_mcp.tools.common import READ_ONLY, tool_errors


def register_git_tools(server: MCPServer, context: ServiceContext) -> None:
    @server.tool(title="Get Git status", annotations=READ_ONLY)
    def get_git_status() -> GitStatus:
        """Report the current branch and staged, modified, deleted, and untracked files."""
        with tool_errors():
            return git_service.get_git_status(context)

    @server.tool(title="Get recent commits", annotations=READ_ONLY)
    def get_recent_commits(
        limit: Annotated[int, Field(ge=1, le=git_service.MAX_COMMITS)] = 10,
    ) -> CommitHistory:
        """List recent commits with hash, author name, date, and subject. Emails are omitted."""
        with tool_errors():
            return git_service.get_recent_commits(context, limit)

    @server.tool(title="Inspect Git diff", annotations=READ_ONLY)
    def inspect_git_diff(
        staged: Annotated[
            bool, Field(description="True for staged changes, false for unstaged changes.")
        ] = False,
        max_bytes: Annotated[int | None, Field(ge=1, description="Truncate the patch.")] = None,
    ) -> GitDiff:
        """Return per-file change counts and a size-limited unified diff.

        External diff drivers and textconv filters configured in the repository are disabled.
        """
        with tool_errors():
            return git_service.inspect_git_diff(context, staged, max_bytes)
