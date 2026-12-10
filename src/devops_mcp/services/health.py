from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TypeVar

from devops_mcp.errors import DevOpsMCPError
from devops_mcp.models import (
    CommitInfo,
    DependencyReport,
    GitStatus,
    HealthReport,
    ProjectSummary,
    PytestRunResult,
    QualityReport,
    Recommendation,
    UnavailableSection,
)
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.dependency_service import inspect_dependencies
from devops_mcp.services.filesystem import summarize_project
from devops_mcp.services.git_service import get_git_status, get_recent_commits
from devops_mcp.services.quality_analyzer import analyze_project_quality
from devops_mcp.services.test_runner import run_project_tests

SectionT = TypeVar("SectionT")
RECENT_COMMIT_COUNT = 5
TESTS_NOT_REQUESTED = (
    "Not requested. Pass include_tests=true to run pytest; this executes project code."
)


class SectionRunner:
    def __init__(self) -> None:
        self.unavailable: list[UnavailableSection] = []

    def attempt(self, section: str, produce: Callable[[], SectionT]) -> SectionT | None:
        try:
            return produce()
        except DevOpsMCPError as error:
            self.unavailable.append(UnavailableSection(section=section, reason=str(error)))
            return None


def structure_facts(structure: ProjectSummary) -> list[str]:
    facts = [f"Scanned {structure.file_count} files in {structure.directory_count} directories."]
    if structure.scan_truncated:
        facts.append("The structure scan stopped at a configured limit, so counts are partial.")
    if structure.languages:
        top = ", ".join(f"{s.language} ({s.file_count})" for s in structure.languages[:3])
        facts.append(f"Most common languages by file count: {top}.")
    return facts


def git_facts(git: GitStatus) -> list[str]:
    branch = f"Current branch: {git.branch}." if git.branch else "HEAD is detached."
    if git.is_clean:
        return [branch, "Working tree is clean."]
    changes = (
        f"Working tree has {len(git.staged)} staged, {len(git.modified)} modified, "
        f"{len(git.deleted)} deleted, {len(git.untracked)} untracked, "
        f"and {len(git.conflicted)} conflicted paths"
    )
    return [branch, changes + (" (list truncated)." if git.truncated else ".")]


def commit_facts(commits: list[CommitInfo]) -> list[str]:
    if not commits:
        return ["The repository has no commits yet."]
    latest = commits[0]
    return [
        f"Most recent commit {latest.short_hash} by {latest.author_name} "
        f"on {latest.authored_at.date().isoformat()}: {latest.subject!r}."
    ]


def dependency_facts(report: DependencyReport) -> list[str]:
    if not report.sources:
        return ["No supported dependency files were found."]
    parsed = [source.path for source in report.sources if source.status == "parsed"]
    failed = [source.path for source in report.sources if source.status != "parsed"]
    facts = [f"{len(report.dependencies)} dependencies declared in: {', '.join(parsed) or 'none'}."]
    if failed:
        facts.append(f"Dependency files that could not be parsed: {', '.join(failed)}.")
    if report.issues:
        facts.append(f"{len(report.issues)} dependency entries were invalid or not followed.")
    return facts


def quality_facts(report: QualityReport) -> list[str]:
    severities = Counter(finding.severity for finding in report.findings)
    breakdown = ", ".join(f"{count} {severity}" for severity, count in severities.items())
    passed = f"{len(report.passed_checks)} quality checks passed"
    if not report.findings:
        return [f"{passed}; no findings."]
    return [f"{passed}; {len(report.findings)} findings ({breakdown})."]


def pytest_facts(result: PytestRunResult) -> list[str]:
    detail = result.summary_line or f"exit code {result.exit_code}"
    return [f"pytest finished with status {result.status!r}: {detail}."]


def build_recommendations(
    git: GitStatus | None,
    dependencies: DependencyReport | None,
    quality: QualityReport | None,
    tests: PytestRunResult | None,
) -> list[Recommendation]:
    recommendations: list[Recommendation] = []
    if tests is not None and tests.status != "passed":
        recommendations.append(
            Recommendation(
                based_on="tests",
                text="Investigate the test run; the investigate_failing_tests prompt guides this.",
            )
        )
    if git is not None and not git.is_clean:
        recommendations.append(
            Recommendation(
                based_on="git",
                text="Review uncommitted changes with inspect_git_diff before trusting results.",
            )
        )
    if dependencies is not None and (
        dependencies.issues or any(s.status != "parsed" for s in dependencies.sources)
    ):
        recommendations.append(
            Recommendation(
                based_on="dependencies",
                text="Fix the dependency declarations reported as malformed or invalid.",
            )
        )
    if quality is not None:
        recommendations += [
            Recommendation(based_on=f"quality:{finding.check_id}", text=finding.recommendation)
            for finding in quality.findings
            if finding.severity != "info"
        ]
    return recommendations


def build_health_report(
    context: ServiceContext, include_tests: bool = False, now: datetime | None = None
) -> HealthReport:
    """Combine every service; sections that fail are reported as unavailable, never guessed."""
    sections = SectionRunner()
    structure = sections.attempt("structure", lambda: summarize_project(context))
    git = sections.attempt("git", lambda: get_git_status(context))
    commits = sections.attempt(
        "recent_commits", lambda: get_recent_commits(context, RECENT_COMMIT_COUNT).commits
    )
    dependencies = sections.attempt("dependencies", lambda: inspect_dependencies(context))
    quality = sections.attempt("quality", lambda: analyze_project_quality(context))
    tests = None
    if include_tests:
        tests = sections.attempt("tests", lambda: run_project_tests(context))
    else:
        sections.unavailable.append(UnavailableSection(section="tests", reason=TESTS_NOT_REQUESTED))
    facts: list[str] = []
    if structure is not None:
        facts += structure_facts(structure)
    if git is not None:
        facts += git_facts(git)
    if commits is not None:
        facts += commit_facts(commits)
    if dependencies is not None:
        facts += dependency_facts(dependencies)
    if quality is not None:
        facts += quality_facts(quality)
    if tests is not None:
        facts += pytest_facts(tests)
    return HealthReport(
        project_name=context.guard.root.name,
        generated_at=now or datetime.now(UTC),
        structure=structure,
        git=git,
        recent_commits=commits,
        dependencies=dependencies,
        quality=quality,
        tests=tests,
        unavailable=sections.unavailable,
        observed_facts=facts,
        recommendations=build_recommendations(git, dependencies, quality, tests),
    )
