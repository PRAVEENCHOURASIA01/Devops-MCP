import os
import shutil
import sys
import time
from pathlib import Path

import pytest

from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.services import process
from devops_mcp.services.process import BoundedBuffer, ProcessRunner

CAPTURE = 1_000_000


@pytest.fixture
def runner() -> ProcessRunner:
    return ProcessRunner(Path(sys.executable))


def run_python(
    runner: ProcessRunner, code: str, cwd: Path, timeout: float = 20
) -> process.ProcessResult:
    return runner.run(
        "python", ["-c", code], cwd=cwd, timeout_seconds=timeout, capture_limit_bytes=CAPTURE
    )


def test_captures_stdout_stderr_and_exit_code(runner: ProcessRunner, tmp_path: Path) -> None:
    code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
    result = run_python(runner, code, tmp_path)
    assert (result.stdout.text.strip(), result.stderr.text.strip(), result.exit_code) == (
        "out",
        "err",
        3,
    )
    assert result.timed_out is False


def test_arguments_are_not_interpreted_by_a_shell(runner: ProcessRunner, tmp_path: Path) -> None:
    marker = tmp_path / "pwned"
    code = "import sys; print(sys.argv[1])"
    result = runner.run(
        "python",
        ["-c", code, f"; touch {marker}"],
        cwd=tmp_path,
        timeout_seconds=20,
        capture_limit_bytes=CAPTURE,
    )
    assert result.stdout.text.strip() == f"; touch {marker}"
    assert not marker.exists()


def test_secrets_in_parent_environment_are_not_inherited(
    runner: ProcessRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    result = run_python(runner, "import os; print(os.environ.get('OPENAI_API_KEY'))", tmp_path)
    assert result.stdout.text.strip() == "None"


def test_stdin_is_closed_so_prompts_cannot_hang(runner: ProcessRunner, tmp_path: Path) -> None:
    result = run_python(runner, "input()", tmp_path, timeout=10)
    assert result.timed_out is False
    assert "EOFError" in result.stderr.text


def test_timeout_kills_the_whole_process_group(runner: ProcessRunner, tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    result = run_python(runner, code, tmp_path, timeout=1.5)
    assert result.timed_out is True
    assert result.exit_code is None
    assert result.duration_seconds < 10
    child_pid = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    pytest.fail("grandchild process survived the timeout")


def test_missing_git_reports_git_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    runner = ProcessRunner(Path(sys.executable))
    with pytest.raises(DevOpsMCPError) as captured:
        runner.run("git", ["status"], cwd=tmp_path, timeout_seconds=5, capture_limit_bytes=CAPTURE)
    assert captured.value.code is ErrorCode.GIT_UNAVAILABLE


def test_vanished_executable_reports_executable_not_found(tmp_path: Path) -> None:
    runner = ProcessRunner(tmp_path / "deleted-python")
    with pytest.raises(DevOpsMCPError) as captured:
        runner.run("python", ["-V"], cwd=tmp_path, timeout_seconds=5, capture_limit_bytes=CAPTURE)
    assert captured.value.code is ErrorCode.EXECUTABLE_NOT_FOUND


def test_buffer_keeps_head_or_tail_and_counts_everything() -> None:
    head = BoundedBuffer(3, "head")
    tail = BoundedBuffer(3, "tail")
    for buffer in (head, tail):
        buffer.append(b"abc")
        buffer.append(b"def")
    assert (head.captured().text, tail.captured().text) == ("abc", "def")
    assert head.captured().total_bytes == tail.captured().total_bytes == 6
    assert head.captured().truncated is True


def test_buffer_never_emits_half_a_multibyte_character() -> None:
    buffer = BoundedBuffer(3, "head")
    buffer.append("ééé".encode())
    assert buffer.captured().text == "é"


def test_huge_output_is_bounded_in_memory_while_process_completes(
    runner: ProcessRunner, tmp_path: Path
) -> None:
    code = "import sys\nfor _ in range(2000):\n    sys.stdout.write('x' * 10000)\nprint('END')"
    result = runner.run(
        "python",
        ["-c", code],
        cwd=tmp_path,
        timeout_seconds=30,
        capture_limit_bytes=1000,
        keep="tail",
    )
    assert result.exit_code == 0
    assert result.stdout.truncated is True
    assert result.stdout.total_bytes > 20_000_000
    assert len(result.stdout.text) == 1000
    assert result.stdout.text.endswith("END\n")
