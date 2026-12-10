import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal

from devops_mcp.errors import DevOpsMCPError, ErrorCode

ExecutableName = Literal["git", "python"]
KeepWindow = Literal["head", "tail"]

READ_CHUNK_BYTES = 65_536
READER_JOIN_SECONDS = 5.0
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
class CapturedOutput:
    text: str
    truncated: bool
    total_bytes: int


@dataclass(frozen=True)
class ProcessResult:
    command: tuple[str, ...]
    exit_code: int | None
    stdout: CapturedOutput
    stderr: CapturedOutput
    duration_seconds: float
    timed_out: bool


class BoundedBuffer:
    """Keeps at most limit bytes of a stream, from its start or its end, and counts the rest."""

    def __init__(self, limit: int, keep: KeepWindow) -> None:
        self.limit = limit
        self.keep = keep
        self.data = bytearray()
        self.total_bytes = 0

    def append(self, chunk: bytes) -> None:
        self.total_bytes += len(chunk)
        if self.keep == "head":
            room = self.limit - len(self.data)
            if room > 0:
                self.data += chunk[:room]
            return
        self.data += chunk
        overflow = len(self.data) - self.limit
        if overflow > 0:
            del self.data[:overflow]

    def captured(self) -> CapturedOutput:
        truncated = self.total_bytes > len(self.data)
        errors = "ignore" if truncated else "replace"
        return CapturedOutput(
            text=bytes(self.data).decode("utf-8", errors=errors),
            truncated=truncated,
            total_bytes=self.total_bytes,
        )


def drain_stream(stream: IO[bytes], buffer: BoundedBuffer) -> None:
    descriptor = stream.fileno()
    while chunk := os.read(descriptor, READ_CHUNK_BYTES):
        buffer.append(chunk)


def start_reader(stream: IO[bytes] | None, buffer: BoundedBuffer) -> threading.Thread:
    if stream is None:
        raise RuntimeError("subprocess pipe was not created")
    reader = threading.Thread(target=drain_stream, args=(stream, buffer), daemon=True)
    reader.start()
    return reader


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
        capture_limit_bytes: int,
        keep: KeepWindow = "head",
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
        stdout_buffer = BoundedBuffer(capture_limit_bytes, keep)
        stderr_buffer = BoundedBuffer(capture_limit_bytes, keep)
        readers = [
            start_reader(process.stdout, stdout_buffer),
            start_reader(process.stderr, stderr_buffer),
        ]
        timed_out = False
        try:
            process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            terminate_process_group(process)
            process.wait()
        for reader, stream in zip(readers, (process.stdout, process.stderr), strict=True):
            reader.join(timeout=READER_JOIN_SECONDS)
            if stream is not None and not reader.is_alive():
                stream.close()
        return ProcessResult(
            command=command,
            exit_code=None if timed_out else process.returncode,
            stdout=stdout_buffer.captured(),
            stderr=stderr_buffer.captured(),
            duration_seconds=round(time.monotonic() - started, 3),
            timed_out=timed_out,
        )
