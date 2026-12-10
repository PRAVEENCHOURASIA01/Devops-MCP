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
from devops_mcp.services.process import ProcessResult, truncate_text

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

STAGED_CHANGE_KINDS: dict[str, StagedChangeKind] = {
    "A": "added",
    "M": "modified",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "T": "type_changed",
}


def run_git(context: ServiceContext, arguments: Sequence[str]) -> ProcessResult:
    result = context.runner.run(
        "git",
        [*GIT_HARDENING_ARGUMENTS, *arguments],
        cwd=context.guard.root,
        timeout_seconds=context.settings.git_timeout_seconds,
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
            f"git {action} failed: {safe_git_message(context, result.stderr)}",
        )
    return result.stdout


def repository_prefix(context: ServiceContext) -> str:
    """Return the project root's path inside its repository, or raise if there is no repository."""
    result = run_git(context, ["rev-parse", "--is-inside-work-tree", "--show-prefix"])
    lines = result.stdout.splitlines()
    if result.exit_code != 0 and "not a git repository" in result.stderr.lower():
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


def parse_status(output: str, prefix: str, max_paths: int) -> GitStatus:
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
        truncated=collector.truncated,
    )


def parse_ahead_behind(value: str | None) -> tuple[int | None, int | None]:
    if not value:
        return None, None
    ahead_text, _, behind_text = value.partition(" ")
    return int(ahead_text.lstrip("+")), int(behind_text.lstrip("-"))


def get_git_status(context: ServiceContext) -> GitStatus:
    prefix = repository_prefix(context)
    arguments = ["status", "--porcelain=v2", "-z", "--branch", "--untracked-files=all", "--", "."]
    output = require_success(context, run_git(context, arguments), "status")
    return parse_status(output, prefix, context.settings.max_listed_paths)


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
    numstat = require_success(
        context, run_git(context, [*base_arguments, "--numstat", "-z"]), "diff"
    )
    patch = require_success(context, run_git(context, base_arguments), "diff")
    files, files_truncated = parse_numstat(numstat, settings.max_listed_paths)
    limited_patch = truncate_text(patch, byte_limit, keep="head")
    return GitDiff(
        staged=staged,
        files=files,
        diff=limited_patch.text,
        total_bytes=len(patch.encode("utf-8")),
        truncated=limited_patch.truncated or files_truncated,
    )
