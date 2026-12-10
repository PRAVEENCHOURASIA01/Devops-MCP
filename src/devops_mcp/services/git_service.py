from collections.abc import Sequence
from datetime import datetime

from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.models import (
    CommitHistory,
    CommitInfo,
    DiffFileStat,
    GitDiff,
    GitStatus,
    StagedChange,
    StagedChangeKind,
)
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.process import KeepWindow, ProcessResult

MAX_COMMITS = 50
FIELD_SEPARATOR = "\x1f"
RECORD_SEPARATOR = "\x1e"

GIT_HARDENING_ARGUMENTS = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "log.showSignature=false",
    "-c",
    "color.ui=false",
    "--no-pager",
    "--no-optional-locks",
)
GIT_ENVIRONMENT = {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
DIFF_SAFETY_ARGUMENTS = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames")
FILTER_DRIVER_KEYS = ("clean", "smudge", "process")
CONTENT_READING_COMMANDS = frozenset({"status", "diff", "log"})

STAGED_CHANGE_KINDS: dict[str, StagedChangeKind] = {
    "A": "added",
    "M": "modified",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "T": "type_changed",
}


def configured_filter_drivers(context: ServiceContext) -> list[str]:
    """List filter driver names from Git config; reading config never runs them."""
    result = run_git(context, ["config", "--name-only", "--get-regexp", r"^filter\."])
    drivers = set()
    for key in result.stdout.text.splitlines():
        driver, _, _setting = key.removeprefix("filter.").rpartition(".")
        if not driver:
            continue
        if "=" in driver:
            raise DevOpsMCPError(
                ErrorCode.GIT_COMMAND_FAILED,
                "Refusing to run Git: a configured filter driver name cannot be disabled safely.",
            )
        drivers.add(driver)
    return sorted(drivers)


def filter_override_arguments(drivers: Sequence[str]) -> list[str]:
    arguments: list[str] = []
    for driver in drivers:
        for key in FILTER_DRIVER_KEYS:
            arguments += ["-c", f"filter.{driver}.{key}="]
        arguments += ["-c", f"filter.{driver}.required=false"]
    return arguments


def run_git(
    context: ServiceContext,
    arguments: Sequence[str],
    capture_limit_bytes: int | None = None,
    keep: KeepWindow = "head",
) -> ProcessResult:
    overrides: list[str] = []
    if arguments[0] in CONTENT_READING_COMMANDS:
        overrides = filter_override_arguments(configured_filter_drivers(context))
    result = context.runner.run(
        "git",
        [*GIT_HARDENING_ARGUMENTS, *overrides, *arguments],
        cwd=context.guard.root,
        timeout_seconds=context.settings.git_timeout_seconds,
        capture_limit_bytes=capture_limit_bytes or context.settings.max_capture_bytes,
        keep=keep,
        environment_overrides=GIT_ENVIRONMENT,
    )
    if result.timed_out:
        raise DevOpsMCPError(
            ErrorCode.PROCESS_TIMEOUT,
            f"git {arguments[0]} exceeded {context.settings.git_timeout_seconds} seconds.",
        )
    return result


def safe_git_message(context: ServiceContext, stderr: str) -> str:
    first_line = next((line for line in stderr.splitlines() if line.strip()), "no details")
    return first_line.replace(str(context.guard.root), "<project>")[:300]


def require_success(context: ServiceContext, result: ProcessResult, action: str) -> str:
    if result.exit_code != 0:
        raise DevOpsMCPError(
            ErrorCode.GIT_COMMAND_FAILED,
            f"git {action} failed: {safe_git_message(context, result.stderr.text)}",
        )
    return result.stdout.text


def complete_records(output: str, truncated: bool) -> tuple[str, bool]:
    """Drop a trailing record cut off by output capture so parsers never see half a record."""
    if not truncated:
        return output, False
    return output[: output.rfind("\0") + 1], True


def repository_prefix(context: ServiceContext) -> str:
    """Return the project root's path inside its repository, or raise if there is no repository."""
    result = run_git(context, ["rev-parse", "--is-inside-work-tree", "--show-prefix"])
    lines = result.stdout.text.splitlines()
    if result.exit_code != 0 and "not a git repository" in result.stderr.text.lower():
        raise DevOpsMCPError(
            ErrorCode.NOT_A_GIT_REPOSITORY, "The project root is not inside a Git repository."
        )
    require_success(context, result, "rev-parse")
    if not lines or lines[0] != "true":
        raise DevOpsMCPError(
            ErrorCode.NOT_A_GIT_REPOSITORY, "The project root is not inside a Git work tree."
        )
    return lines[1] if len(lines) > 1 else ""


def strip_prefix(path: str, prefix: str) -> str:
    return path[len(prefix) :] if prefix and path.startswith(prefix) else path


class StatusCollector:
    def __init__(self, prefix: str, max_paths: int) -> None:
        self.prefix = prefix
        self.max_paths = max_paths
        self.listed = 0
        self.truncated = False
        self.staged: list[StagedChange] = []
        self.modified: list[str] = []
        self.deleted: list[str] = []
        self.untracked: list[str] = []
        self.conflicted: list[str] = []

    def has_room(self) -> bool:
        if self.listed >= self.max_paths:
            self.truncated = True
            return False
        self.listed += 1
        return True

    def add_path(self, bucket: list[str], path: str) -> None:
        if self.has_room():
            bucket.append(strip_prefix(path, self.prefix))

    def add_tracked(self, status_code: str, path: str, original_path: str | None) -> None:
        index_status, worktree_status = status_code[0], status_code[1]
        if index_status in STAGED_CHANGE_KINDS and self.has_room():
            self.staged.append(
                StagedChange(
                    path=strip_prefix(path, self.prefix),
                    change=STAGED_CHANGE_KINDS[index_status],
                    original_path=strip_prefix(original_path, self.prefix)
                    if original_path
                    else None,
                )
            )
        if worktree_status in {"M", "T"}:
            self.add_path(self.modified, path)
        elif worktree_status == "D":
            self.add_path(self.deleted, path)


def parse_status(output: str, prefix: str, max_paths: int, output_truncated: bool) -> GitStatus:
    """Parse `git status --porcelain=v2 -z --branch` output."""
    headers: dict[str, str] = {}
    collector = StatusCollector(prefix, max_paths)
    tokens = output.split("\0")
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token.startswith("# "):
            key, _, value = token[2:].partition(" ")
            headers[key] = value
        elif token.startswith("1 "):
            fields = token.split(" ", 8)
            collector.add_tracked(fields[1], fields[8], None)
        elif token.startswith("2 "):
            fields = token.split(" ", 9)
            collector.add_tracked(fields[1], fields[9], tokens[index])
            index += 1
        elif token.startswith("u "):
            collector.add_path(collector.conflicted, token.split(" ", 10)[10])
        elif token.startswith("? "):
            collector.add_path(collector.untracked, token[2:])
    ahead, behind = parse_ahead_behind(headers.get("branch.ab"))
    head = headers.get("branch.head")
    oid = headers.get("branch.oid")
    return GitStatus(
        branch=None if head in {None, "(detached)"} else head,
        head_commit=None if oid in {None, "(initial)"} else oid,
        upstream=headers.get("branch.upstream"),
        ahead=ahead,
        behind=behind,
        is_clean=collector.listed == 0,
        staged=collector.staged,
        modified=collector.modified,
        deleted=collector.deleted,
        untracked=collector.untracked,
        conflicted=collector.conflicted,
        truncated=collector.truncated or output_truncated,
    )


def parse_ahead_behind(value: str | None) -> tuple[int | None, int | None]:
    if not value:
        return None, None
    ahead_text, _, behind_text = value.partition(" ")
    return int(ahead_text.lstrip("+")), int(behind_text.lstrip("-"))


def get_git_status(context: ServiceContext) -> GitStatus:
    prefix = repository_prefix(context)
    arguments = ["status", "--porcelain=v2", "-z", "--branch", "--untracked-files=all", "--", "."]
    result = run_git(context, arguments)
    output, truncated = complete_records(
        require_success(context, result, "status"), result.stdout.truncated
    )
    return parse_status(output, prefix, context.settings.max_listed_paths, truncated)


def has_commits(context: ServiceContext) -> bool:
    return run_git(context, ["rev-parse", "--verify", "--quiet", "HEAD"]).exit_code == 0


def get_recent_commits(context: ServiceContext, limit: int = 10) -> CommitHistory:
    if not 1 <= limit <= MAX_COMMITS:
        raise DevOpsMCPError(
            ErrorCode.INVALID_ARGUMENT, f"limit must be between 1 and {MAX_COMMITS}."
        )
    repository_prefix(context)
    if not has_commits(context):
        return CommitHistory(commits=[], requested_limit=limit)
    log_format = FIELD_SEPARATOR.join(["%H", "%h", "%an", "%aI", "%s"]) + RECORD_SEPARATOR
    arguments = ["log", f"-n{limit}", "--no-color", f"--format={log_format}", "--", "."]
    output = require_success(context, run_git(context, arguments), "log")
    commits = []
    for record in output.split(RECORD_SEPARATOR):
        if not record.strip():
            continue
        full_hash, short_hash, author_name, authored_at, subject = record.strip("\n").split(
            FIELD_SEPARATOR, 4
        )
        commits.append(
            CommitInfo(
                hash=full_hash,
                short_hash=short_hash,
                author_name=author_name,
                authored_at=datetime.fromisoformat(authored_at),
                subject=subject,
            )
        )
    return CommitHistory(commits=commits, requested_limit=limit)


def parse_numstat(output: str, max_paths: int) -> tuple[list[DiffFileStat], bool]:
    files = []
    records = [record for record in output.split("\0") if record]
    for record in records[:max_paths]:
        additions, deletions, path = record.split("\t", 2)
        binary = additions == "-" and deletions == "-"
        files.append(
            DiffFileStat(
                path=path,
                additions=None if binary else int(additions),
                deletions=None if binary else int(deletions),
                binary=binary,
            )
        )
    return files, len(records) > max_paths


def inspect_git_diff(
    context: ServiceContext, staged: bool = False, max_bytes: int | None = None
) -> GitDiff:
    settings = context.settings
    if max_bytes is not None and max_bytes < 1:
        raise DevOpsMCPError(ErrorCode.INVALID_ARGUMENT, "max_bytes must be at least 1.")
    byte_limit = min(max_bytes or settings.max_diff_bytes, settings.max_diff_bytes)
    repository_prefix(context)
    base_arguments = ["diff", *DIFF_SAFETY_ARGUMENTS, "--relative"]
    if staged:
        base_arguments.append("--cached")
    numstat_result = run_git(context, [*base_arguments, "--numstat", "-z"])
    numstat, numstat_truncated = complete_records(
        require_success(context, numstat_result, "diff"), numstat_result.stdout.truncated
    )
    patch_result = run_git(context, base_arguments, capture_limit_bytes=byte_limit)
    patch = require_success(context, patch_result, "diff")
    files, files_truncated = parse_numstat(numstat, settings.max_listed_paths)
    return GitDiff(
        staged=staged,
        files=files,
        diff=patch,
        total_bytes=patch_result.stdout.total_bytes,
        truncated=patch_result.stdout.truncated or files_truncated or numstat_truncated,
    )
