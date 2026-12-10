import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from devops_mcp.errors import DevOpsMCPError, ErrorCode

ENV_PREFIX = "DEVOPS_MCP_"
EXTRA_EXCLUDED_DIRS_ENV = f"{ENV_PREFIX}EXTRA_EXCLUDED_DIRS"

DEFAULT_EXCLUDED_DIR_PATTERNS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        ".eggs",
        "*.egg-info",
        "build",
        "dist",
        "site-packages",
        "htmlcov",
        ".idea",
        ".vscode",
        ".next",
        "target",
    }
)

DEFAULT_BLOCKED_PATH_PATTERNS: frozenset[str] = frozenset(
    {
        ".git",
        ".env",
        ".env.*",
        "*.pem",
        "*.key",
        "*.p12",
        "*.pfx",
        "*.keystore",
        "id_rsa*",
        "id_dsa*",
        "id_ecdsa*",
        "id_ed25519*",
        ".netrc",
        ".npmrc",
        ".pypirc",
    }
)

PATTERN_FIELDS: frozenset[str] = frozenset({"excluded_dir_patterns", "blocked_path_patterns"})


class ServerSettings(BaseModel):
    """Immutable server configuration, fixed when the server starts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    project_root: Path
    python_executable: Path = Field(default_factory=lambda: Path(sys.executable))
    max_file_bytes: int = Field(default=1_000_000, gt=0, le=20_000_000)
    max_tree_entries: int = Field(default=2_000, gt=0, le=50_000)
    max_tree_depth: int = Field(default=8, gt=0, le=32)
    max_search_results: int = Field(default=200, gt=0, le=5_000)
    max_scanned_files: int = Field(default=5_000, gt=0, le=100_000)
    max_listed_paths: int = Field(default=500, gt=0, le=10_000)
    max_line_chars: int = Field(default=400, gt=0, le=10_000)
    max_diff_bytes: int = Field(default=200_000, gt=0, le=5_000_000)
    max_process_output_bytes: int = Field(default=100_000, gt=0, le=5_000_000)
    max_capture_bytes: int = Field(default=10_000_000, gt=0, le=200_000_000)
    max_search_bytes: int = Field(default=50_000_000, gt=0, le=1_000_000_000)
    git_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    default_test_timeout_seconds: float = Field(default=60.0, gt=0)
    max_test_timeout_seconds: float = Field(default=300.0, gt=0, le=3_600)
    excluded_dir_patterns: frozenset[str] = DEFAULT_EXCLUDED_DIR_PATTERNS
    blocked_path_patterns: frozenset[str] = DEFAULT_BLOCKED_PATH_PATTERNS

    @field_validator("project_root")
    @classmethod
    def _validate_project_root(cls, value: Path) -> Path:
        try:
            resolved_root = value.expanduser().resolve(strict=True)
        except (FileNotFoundError, RuntimeError) as error:
            raise ValueError("project root does not exist") from error
        if not resolved_root.is_dir():
            raise ValueError("project root is not a directory")
        if resolved_root == Path(resolved_root.anchor):
            raise ValueError("the filesystem root cannot be used as a project root")
        if Path.home().resolve().is_relative_to(resolved_root):
            raise ValueError(
                "the home directory or a directory containing it cannot be used as a project root"
            )
        return resolved_root

    @field_validator("python_executable")
    @classmethod
    def _validate_python_executable(cls, value: Path) -> Path:
        executable = value.expanduser().absolute()
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise ValueError("python executable does not exist or is not executable")
        return executable

    @field_validator("excluded_dir_patterns", "blocked_path_patterns")
    @classmethod
    def _validate_patterns(cls, value: frozenset[str]) -> frozenset[str]:
        for pattern in value:
            if not pattern or "/" in pattern or "\\" in pattern:
                raise ValueError(f"invalid name pattern {pattern!r}: use a bare name or glob")
        return value

    @model_validator(mode="after")
    def _validate_timeouts(self) -> Self:
        if self.default_test_timeout_seconds > self.max_test_timeout_seconds:
            raise ValueError("default test timeout cannot exceed the maximum test timeout")
        return self


def parse_pattern_list(raw_value: str) -> frozenset[str]:
    return frozenset(part.strip() for part in raw_value.split(",") if part.strip())


def env_var_name(field_name: str) -> str:
    return f"{ENV_PREFIX}{field_name.upper()}"


def load_settings(
    project_root: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> ServerSettings:
    """Build settings from an explicit project root and DEVOPS_MCP_* environment variables."""
    environment = os.environ if environ is None else environ
    values: dict[str, object] = {}
    for field_name in ServerSettings.model_fields:
        if field_name in PATTERN_FIELDS:
            continue
        raw_value = environment.get(env_var_name(field_name), "").strip()
        if raw_value:
            values[field_name] = raw_value
    extra_excluded = parse_pattern_list(environment.get(EXTRA_EXCLUDED_DIRS_ENV, ""))
    if extra_excluded:
        values["excluded_dir_patterns"] = DEFAULT_EXCLUDED_DIR_PATTERNS | extra_excluded
    if project_root is not None:
        values["project_root"] = project_root
    if "project_root" not in values:
        raise DevOpsMCPError(
            ErrorCode.INVALID_CONFIGURATION,
            "No project root configured. "
            f"Pass --project-root or set {env_var_name('project_root')}.",
        )
    try:
        return ServerSettings.model_validate(values)
    except ValidationError as error:
        raise DevOpsMCPError(
            ErrorCode.INVALID_CONFIGURATION, summarize_validation_error(error)
        ) from error


def summarize_validation_error(error: ValidationError) -> str:
    problems = []
    for detail in error.errors():
        location = ".".join(str(part) for part in detail["loc"]) or "settings"
        problems.append(f"{location}: {detail['msg']}")
    return "; ".join(problems)
