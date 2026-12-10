import os
from collections.abc import Iterable
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from devops_mcp.config import ServerSettings
from devops_mcp.errors import DevOpsMCPError, ErrorCode

MAX_PATH_ARGUMENT_CHARS = 1_024
BINARY_SNIFF_BYTES = 8_192


def describe_path_argument(raw_path: str) -> str:
    shortened = raw_path if len(raw_path) <= 120 else f"{raw_path[:117]}..."
    return repr(shortened)


def matches_any(name: str, patterns: Iterable[str]) -> bool:
    """Match case-insensitively, because macOS and Windows filesystems usually are."""
    folded_name = name.casefold()
    return any(fnmatchcase(folded_name, pattern.casefold()) for pattern in patterns)


class PathGuard:
    """Turns untrusted relative paths into canonical paths that stay inside the project root."""

    def __init__(self, settings: ServerSettings) -> None:
        self.root = settings.project_root
        self.blocked_patterns = settings.blocked_path_patterns
        self.excluded_dir_patterns = settings.excluded_dir_patterns

    def resolve(self, raw_path: str) -> Path:
        if not raw_path or len(raw_path) > MAX_PATH_ARGUMENT_CHARS or "\x00" in raw_path:
            raise DevOpsMCPError(ErrorCode.INVALID_ARGUMENT, "Path argument is empty or invalid.")
        requested = Path(raw_path)
        if requested.is_absolute() or requested.drive or raw_path.startswith("~"):
            raise DevOpsMCPError(
                ErrorCode.PATH_OUTSIDE_ROOT,
                f"Path {describe_path_argument(raw_path)} must be relative to the project root.",
            )
        try:
            canonical = (self.root / requested).resolve()
        except (OSError, RuntimeError) as error:
            raise DevOpsMCPError(
                ErrorCode.INVALID_ARGUMENT,
                f"Path {describe_path_argument(raw_path)} could not be resolved.",
            ) from error
        if not canonical.is_relative_to(self.root):
            raise DevOpsMCPError(
                ErrorCode.PATH_OUTSIDE_ROOT,
                f"Path {describe_path_argument(raw_path)} resolves outside the project root.",
            )
        if self.is_blocked(canonical):
            raise DevOpsMCPError(
                ErrorCode.PATH_BLOCKED,
                f"Path {describe_path_argument(raw_path)} matches a blocked pattern "
                "such as secrets or version-control internals.",
            )
        if not canonical.exists():
            raise DevOpsMCPError(
                ErrorCode.PATH_NOT_FOUND,
                f"Path {describe_path_argument(raw_path)} does not exist in the project.",
            )
        return canonical

    def exists_inside(self, raw_path: str) -> bool:
        """Report whether a path exists after resolution without leaving the root."""
        canonical = (self.root / raw_path).resolve()
        return canonical.is_relative_to(self.root) and canonical.exists()

    def relative(self, path: Path) -> str:
        relative_path = PurePosixPath(path.relative_to(self.root).as_posix())
        return str(relative_path) if relative_path.parts else "."

    def is_blocked(self, path: Path) -> bool:
        return any(
            matches_any(part, self.blocked_patterns) for part in path.relative_to(self.root).parts
        )

    def is_excluded_dir_name(self, name: str) -> bool:
        return matches_any(name, self.excluded_dir_patterns)


def read_regular_file_bytes(path: Path, max_bytes: int) -> bytes:
    """Read at most max_bytes + 1 bytes without following a symlink in the final component."""
    no_follow_flag = getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, os.O_RDONLY | no_follow_flag)
    with os.fdopen(descriptor, "rb") as handle:
        return handle.read(max_bytes + 1)


def looks_binary(data: bytes) -> bool:
    return b"\x00" in data[:BINARY_SNIFF_BYTES]
