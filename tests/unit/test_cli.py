from pathlib import Path

import pytest

from devops_mcp import cli


def test_version_flag_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as captured:
        cli.main(["--version"])
    assert captured.value.code == 0
    assert "devops-mcp 0.1.0" in capsys.readouterr().out


def test_invalid_root_returns_exit_code_two_without_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["serve", "--project-root", str(tmp_path / "missing")]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "INVALID_CONFIGURATION" in output.err


def test_non_loopback_http_host_is_refused_before_loading_settings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    arguments = ["serve", "--transport", "streamable-http", "--host", "192.168.1.5"]
    assert cli.main(arguments) == 2
    assert "loopback" in capsys.readouterr().err


def test_stdio_mode_builds_server_and_runs_stdio(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        "mcp.server.MCPServer.run",
        lambda self, transport, **kwargs: calls.append((transport, kwargs)),
    )
    assert cli.main(["serve", "--project-root", str(project_root)]) == 0
    assert calls == [("stdio", {})]


def test_http_mode_binds_to_requested_loopback_port(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        "mcp.server.MCPServer.run",
        lambda self, transport, **kwargs: calls.append((transport, kwargs)),
    )
    arguments = ["serve", "--project-root", str(project_root), "--transport", "streamable-http"]
    assert cli.main([*arguments, "--port", "9123"]) == 0
    assert calls == [("streamable-http", {"host": "127.0.0.1", "port": 9123})]
