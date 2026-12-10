import subprocess
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from support import write_files

pytestmark = pytest.mark.anyio


def server_parameters(project_root: Path) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "devops_mcp", "serve", "--project-root", str(project_root)],
    )


async def test_real_stdio_subprocess_serves_discovery_and_calls(project_root: Path) -> None:
    write_files(project_root, {"README.md": "# Demo\n", "app.py": "print('hello')\n"})
    async with Client(server_parameters(project_root)) as client:
        tools = await client.list_tools()
        assert len(tools.tools) == 10
        result = await client.call_tool("read_project_file", {"path": "app.py"})
        assert result.is_error is False
        assert result.structured_content is not None
        assert result.structured_content["content"] == "print('hello')\n"
        resource = await client.read_resource("project://overview")
        assert resource.contents


def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "devops_mcp", *arguments],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_invalid_project_root_fails_fast_with_message_on_stderr(tmp_path: Path) -> None:
    result = run_cli("serve", "--project-root", str(tmp_path / "missing"))
    assert result.returncode == 2
    assert "INVALID_CONFIGURATION" in result.stderr
    assert result.stdout == ""


def test_http_mode_refuses_non_loopback_binding(project_root: Path) -> None:
    result = run_cli(
        "serve",
        "--project-root",
        str(project_root),
        "--transport",
        "streamable-http",
        "--host",
        "0.0.0.0",
    )
    assert result.returncode == 2
    assert "loopback" in result.stderr
