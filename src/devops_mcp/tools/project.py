from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

from devops_mcp.models import FileContent, ProjectOverview, SearchResult
from devops_mcp.services import filesystem
from devops_mcp.services.context import ServiceContext
from devops_mcp.tools.common import READ_ONLY, tool_errors

RelativePath = Annotated[
    str,
    Field(min_length=1, max_length=1024, description="Path relative to the project root."),
]


def register_project_tools(server: MCPServer, context: ServiceContext) -> None:
    @server.tool(title="Inspect project structure", annotations=READ_ONLY)
    def inspect_project(
        subpath: Annotated[
            str, Field(max_length=1024, description="Directory relative to the project root.")
        ] = ".",
        max_depth: Annotated[
            int | None,
            Field(ge=1, le=32, description="How many directory levels to list."),
        ] = None,
    ) -> ProjectOverview:
        """List the project's files and directories with counts and detected languages.

        Virtual environments, caches, build output, and VCS internals are skipped.
        Symlinks are listed but never followed.
        """
        with tool_errors():
            return filesystem.inspect_project(context, subpath, max_depth)

    @server.tool(title="Read a project file", annotations=READ_ONLY)
    def read_project_file(
        path: RelativePath,
        start_line: Annotated[int | None, Field(ge=1, description="First line, 1-based.")] = None,
        end_line: Annotated[int | None, Field(ge=1, description="Last line, inclusive.")] = None,
    ) -> FileContent:
        """Read a UTF-8 text file inside the project, optionally a line range.

        Binary files, files over the size limit, secrets such as .env, and paths
        outside the project root are refused.
        """
        with tool_errors():
            return filesystem.read_project_file(context, path, start_line, end_line)

    @server.tool(title="Search the codebase", annotations=READ_ONLY)
    def search_codebase(
        query: Annotated[
            str, Field(min_length=1, max_length=200, description="Literal text to find.")
        ],
        extensions: Annotated[
            list[str] | None,
            Field(max_length=20, description="Only search these extensions, e.g. ['py', 'md']."),
        ] = None,
        case_sensitive: bool = False,
        max_results: Annotated[int | None, Field(ge=1, le=5000)] = None,
    ) -> SearchResult:
        """Find a literal string (not a regex) in project text files.

        Returns file paths, line numbers, and matching lines. Binary, oversized,
        ignored, and secret files are skipped.
        """
        with tool_errors():
            return filesystem.search_codebase(
                context, query, extensions, case_sensitive, max_results
            )
