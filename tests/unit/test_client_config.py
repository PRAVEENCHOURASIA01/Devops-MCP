import json
import shlex
import sys
from pathlib import Path

import pytest

from devops_mcp import cli
from devops_mcp.client_config import render_client_config

EXPECTED_ARGUMENTS = ["-m", "devops_mcp", "serve", "--project-root"]


def test_claude_desktop_config_uses_absolute_interpreter(project_root: Path) -> None:
    entry = json.loads(render_client_config(project_root, "claude-desktop"))["mcpServers"][
        "devops-mcp"
    ]
    assert entry["command"] == sys.executable
    assert Path(entry["command"]).is_absolute()
    assert entry["args"] == [*EXPECTED_ARGUMENTS, str(project_root)]


def test_vscode_config_declares_stdio_type(project_root: Path) -> None:
    entry = json.loads(render_client_config(project_root, "vscode"))["servers"]["devops-mcp"]
    assert entry["type"] == "stdio"
    assert entry["args"][-1] == str(project_root)


def test_claude_code_command_is_shell_safe_for_paths_with_spaces(tmp_path: Path) -> None:
    root = tmp_path / "my project"
    root.mkdir()
    command = render_client_config(root, "claude-code")
    assert shlex.split(command)[-1] == str(root)
    assert shlex.split(command)[:5] == ["claude", "mcp", "add", "devops-mcp", "--"]


def test_cli_validates_root_before_printing_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["client-config", "--project-root", str(tmp_path / "missing")]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "INVALID_CONFIGURATION" in output.err


def test_cli_prints_canonical_root(project_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dotted = project_root / ".." / project_root.name
    assert cli.main(["client-config", "--project-root", str(dotted)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["mcpServers"]["devops-mcp"]["args"][-1] == str(project_root)
