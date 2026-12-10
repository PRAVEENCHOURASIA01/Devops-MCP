from collections.abc import Iterator
from contextlib import contextmanager

from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.types import ToolAnnotations

from devops_mcp.errors import DevOpsMCPError

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
EXECUTES_PROJECT_CODE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=False,
)


@contextmanager
def tool_errors() -> Iterator[None]:
    """Convert anticipated service failures into MCP tool errors the model can read."""
    try:
        yield
    except DevOpsMCPError as error:
        raise ToolError(str(error)) from error


@contextmanager
def resource_errors() -> Iterator[None]:
    try:
        yield
    except DevOpsMCPError as error:
        raise ResourceError(str(error)) from error
