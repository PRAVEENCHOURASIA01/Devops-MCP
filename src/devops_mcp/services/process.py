import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from devops_mcp.errors import DevOpsMCPError, ErrorCode

ExecutableName = Literal["git", "python"]

INHERITED_ENVIRONMENT_KEYS = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "SYSTEMROOT",
)


@dataclass(frozen=True)
class ProcessResult:
    command: tuple[str, ...]
    exit_code: int | None
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool


@dataclass(frozen=True)
class TruncatedText:
    text: str
    truncated: bool


def truncate_text(text: str, max_bytes: int, keep: Literal["head", "tail"]) -> TruncatedText:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return TruncatedText(text, truncated=False)
    window = encoded[:max_bytes] if keep == "head" else encoded[-max_bytes:]
    return TruncatedText(window.decode("utf-8", errors="ignore"), truncated=True)


def minimal_environment(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    environment = {key: os.environ[key] for key in INHERITED_ENVIRONMENT_KEYS if key in os.environ}
    environment.update(overrides or {})
    return environment


def terminate_process_group(process: subprocess.Popen[bytes]) -> None:
    if sys.platform == "win32":
        process.kill()
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return


class ProcessRunner:
    """Runs only allowlisted executables, with argument lists, no shell, and a hard timeout."""

    def __init__(self, python_executable: Path, git_executable: str | None = None) -> None:
        resolved_git = git_executable or shutil.which("git")
        self._executables: dict[ExecutableName, str | None] = {
            "git": resolved_git,
            "python": str(python_executable),
        }

    def executable_path(self, name: ExecutableName) -> str:
        executable = self._executables[name]
        if executable is None:
            code = ErrorCode.GIT_UNAVAILABLE if name == "git" else ErrorCode.EXECUTABLE_NOT_FOUND
            raise DevOpsMCPError(code, f"The {name} executable was not found on this system.")
        return executable

    def run(
        self,
        name: ExecutableName,
        arguments: Sequence[str],
        *,
        cwd: Path,
        timeout_seconds: float,
        environment_overrides: Mapping[str, str] | None = None,
    ) -> ProcessResult:
        command = (self.executable_path(name), *arguments)
        started = time.monotonic()
        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=minimal_environment(environment_overrides),
                shell=False,
                start_new_session=sys.platform != "win32",
            )
        except FileNotFoundError as error:
            raise DevOpsMCPError(
                ErrorCode.EXECUTABLE_NOT_FOUND, f"The {name} executable could not be started."
            ) from error
        timed_out = False
        try:
            stdout_bytes, stderr_bytes = process.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            terminate_process_group(process)
            stdout_bytes, stderr_bytes = process.communicate()
        return ProcessResult(
            command=command,
            exit_code=None if timed_out else process.returncode,
            stdout=stdout_bytes.decode("utf-8", errors="replace"),
            stderr=stderr_bytes.decode("utf-8", errors="replace"),
            duration_seconds=round(time.monotonic() - started, 3),
            timed_out=timed_out,
        )
