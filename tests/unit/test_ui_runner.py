import socket
from pathlib import Path

import pytest

from devops_mcp import cli
from devops_mcp.errors import DevOpsMCPError
from devops_mcp.ui import runner


def occupied_port() -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind((runner.LOOPBACK, 0))
    listener.listen()
    return listener


def test_find_free_port_skips_a_port_that_is_in_use() -> None:
    with occupied_port() as listener:
        busy = listener.getsockname()[1]
        assert runner.find_free_port(busy, attempts=5) != busy


def test_find_free_port_reports_when_every_candidate_is_busy() -> None:
    with occupied_port() as listener:
        busy = listener.getsockname()[1]
        with pytest.raises(DevOpsMCPError, match="No free port"):
            runner.find_free_port(busy, attempts=1)


def test_invalid_project_root_exits_before_starting_a_server(tmp_path: Path) -> None:
    lines: list[str] = []
    assert runner.run_dashboard(str(tmp_path / "missing"), write=lines.append) == 2
    assert "INVALID_CONFIGURATION" in lines[0]


def test_ui_command_passes_options_to_the_dashboard(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str | None, int, bool]] = []

    def fake_run(project: str | None, port: int, open_browser: bool) -> int:
        calls.append((project, port, open_browser))
        return 0

    monkeypatch.setattr(cli, "run_dashboard", fake_run)
    arguments = ["ui", "--project-root", str(project_root), "--port", "9100", "--no-browser"]
    assert cli.main(arguments) == 0
    assert cli.main(["ui"]) == 0
    assert calls == [(str(project_root), 9100, False), (None, runner.DEFAULT_PORT, True)]
