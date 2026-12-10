from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

EntryKind = Literal["file", "directory", "symlink"]
Severity = Literal["info", "low", "medium", "high"]
PytestStatus = Literal[
    "passed",
    "failed",
    "interrupted",
    "internal_error",
    "usage_error",
    "no_tests_collected",
    "timed_out",
]
StagedChangeKind = Literal["added", "modified", "deleted", "renamed", "copied", "type_changed"]


class TreeEntry(BaseModel):
    path: str
    kind: EntryKind
    size_bytes: int | None = None


class LanguageStat(BaseModel):
    language: str
    file_count: int


class ProjectSummary(BaseModel):
    project_name: str
    subpath: str
    file_count: int
    directory_count: int
    languages: list[LanguageStat]
    extension_counts: dict[str, int]
    skipped_excluded_dirs: list[str]
    skipped_symlinks: int
    scan_truncated: bool = Field(description="True when the scan stopped at a configured limit.")


class ProjectOverview(ProjectSummary):
    max_depth: int
    entries: list[TreeEntry]
    entries_truncated: bool


class FileContent(BaseModel):
    path: str
    size_bytes: int
    total_lines: int
    start_line: int
    end_line: int
    content: str


class SearchMatch(BaseModel):
    path: str
    line_number: int
    line: str
    line_truncated: bool


class SearchResult(BaseModel):
    query: str
    case_sensitive: bool
    extensions: list[str]
    matches: list[SearchMatch]
    files_scanned: int
    files_skipped_unreadable: int
    truncated: bool


class StagedChange(BaseModel):
    path: str
    change: StagedChangeKind
    original_path: str | None = None


class GitStatus(BaseModel):
    branch: str | None = Field(description="Current branch, or None when HEAD is detached.")
    head_commit: str | None
    upstream: str | None
    ahead: int | None
    behind: int | None
    is_clean: bool
    staged: list[StagedChange]
    modified: list[str]
    deleted: list[str]
    untracked: list[str]
    conflicted: list[str]
    truncated: bool


class CommitInfo(BaseModel):
    hash: str
    short_hash: str
    author_name: str
    authored_at: datetime
    subject: str


class CommitHistory(BaseModel):
    commits: list[CommitInfo]
    requested_limit: int


class DiffFileStat(BaseModel):
    path: str
    additions: int | None
    deletions: int | None
    binary: bool


class GitDiff(BaseModel):
    staged: bool
    files: list[DiffFileStat]
    diff: str
    total_bytes: int
    truncated: bool


class PytestCounts(BaseModel):
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    xfailed: int = 0
    xpassed: int = 0
    deselected: int = 0


class PytestRunResult(BaseModel):
    executed_subprocess: Literal[True] = True
    command: list[str]
    status: PytestStatus
    exit_code: int | None
    duration_seconds: float
    timeout_seconds: float
    counts: PytestCounts | None
    summary_line: str | None
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool


class Dependency(BaseModel):
    name: str
    normalized_name: str
    specifier: str | None
    extras: list[str]
    marker: str | None
    group: str
    source: str


class DependencyIssue(BaseModel):
    source: str
    location: str
    problem: str


class DependencySource(BaseModel):
    path: str
    format: Literal["pyproject", "requirements"]
    status: Literal["parsed", "malformed", "unreadable"]
    error: str | None = None


class DependencyReport(BaseModel):
    sources: list[DependencySource]
    dependencies: list[Dependency]
    issues: list[DependencyIssue]


class QualityFinding(BaseModel):
    check_id: str
    severity: Severity
    title: str
    explanation: str
    recommendation: str
    evidence: str


class QualityReport(BaseModel):
    findings: list[QualityFinding]
    passed_checks: list[str]
    disclaimer: str


class UnavailableSection(BaseModel):
    section: str
    reason: str


class Recommendation(BaseModel):
    based_on: str
    text: str


class HealthReport(BaseModel):
    project_name: str
    generated_at: datetime
    structure: ProjectSummary | None
    git: GitStatus | None
    recent_commits: list[CommitInfo] | None
    dependencies: DependencyReport | None
    quality: QualityReport | None
    tests: PytestRunResult | None
    unavailable: list[UnavailableSection]
    observed_facts: list[str] = Field(description="Statements read directly from tool output.")
    recommendations: list[Recommendation] = Field(
        description="Heuristic suggestions derived from the observed facts."
    )
