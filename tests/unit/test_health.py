from datetime import UTC, datetime
from pathlib import Path

from devops_mcp.services.context import ServiceContext
from devops_mcp.services.health import build_health_report
from support import GitRepo, write_files

FIXED_TIME = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
PROJECT_FILES: dict[str, str | bytes] = {
    "README.md": "# Demo\n",
    "pyproject.toml": '[project]\nname = "demo"\ndependencies = ["requests>=2"]\n',
    "tests/test_math.py": "def test_ok():\n    assert True\n\ndef test_bad():\n    assert False\n",
}


def test_full_report_combines_sections_and_separates_facts_from_advice(
    context: ServiceContext, git_repo: GitRepo, project_root: Path
) -> None:
    git_repo.commit("Add demo project", PROJECT_FILES)
    write_files(project_root, {"README.md": "# Demo changed\n"})
    report = build_health_report(context, include_tests=True, now=FIXED_TIME)
    assert report.generated_at == FIXED_TIME
    assert report.unavailable == []
    assert report.git is not None
    assert report.git.modified == ["README.md"]
    assert report.tests is not None
    assert report.tests.status == "failed"
    assert report.recent_commits is not None
    assert report.recent_commits[0].subject == "Add demo project"
    facts = " ".join(report.observed_facts)
    assert "Current branch: main." in facts
    assert "1 dependencies declared in: pyproject.toml." in facts
    assert "1 failed, 1 passed" in facts
    based_on = {recommendation.based_on for recommendation in report.recommendations}
    assert {"tests", "git", "quality:license_present"} <= based_on


def test_missing_git_is_reported_as_unavailable_not_invented(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, PROJECT_FILES)
    report = build_health_report(context)
    unavailable = {section.section: section.reason for section in report.unavailable}
    assert unavailable["git"].startswith("NOT_A_GIT_REPOSITORY")
    assert unavailable["recent_commits"].startswith("NOT_A_GIT_REPOSITORY")
    assert (report.git, report.recent_commits) == (None, None)
    assert report.structure is not None
    assert not any("branch" in fact.lower() for fact in report.observed_facts)
    assert all(rec.based_on != "git" for rec in report.recommendations)


def test_tests_are_not_executed_unless_requested(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, PROJECT_FILES)
    report = build_health_report(context)
    assert report.tests is None
    reasons = {section.section: section.reason for section in report.unavailable}
    assert "executes project code" in reasons["tests"]
    assert not any(fact.startswith("pytest") for fact in report.observed_facts)


def test_project_without_dependency_files_states_that_fact(context: ServiceContext) -> None:
    report = build_health_report(context)
    assert "No supported dependency files were found." in report.observed_facts
