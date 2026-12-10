import json
import shlex
import sys
from pathlib import Path
from typing import Literal

from devops_mcp.server import SERVER_NAME

ClientName = Literal["claude-desktop", "vscode", "claude-code"]
CLIENT_NAMES: tuple[ClientName, ...] = ("claude-desktop", "vscode", "claude-code")


def server_command(project_root: Path) -> tuple[str, list[str]]:
    """Use this environment's absolute Python so hosts need no PATH or uv lookup."""
    return sys.executable, ["-m", "devops_mcp", "serve", "--project-root", str(project_root)]


def render_client_config(project_root: Path, client: ClientName) -> str:
    command, arguments = server_command(project_root)
    if client == "claude-desktop":
        entry = {"command": command, "args": arguments}
        return json.dumps({"mcpServers": {SERVER_NAME: entry}}, indent=2)
    if client == "vscode":
        entry = {"type": "stdio", "command": command, "args": arguments}
        return json.dumps({"servers": {SERVER_NAME: entry}}, indent=2)
    return shlex.join(["claude", "mcp", "add", SERVER_NAME, "--", command, *arguments])
