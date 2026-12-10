from pathlib import Path

from devops_mcp.models import QualityReport
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.quality_analyzer import analyze_project_quality
from support import write_files

WELL_CONFIGURED_PROJECT: dict[str, str | bytes] = {
    "README.md": "# Demo\n",
    "LICENSE": "MIT\n",
    ".gitignore": ".venv/\n.env\n",
    "pyproject.toml": '[project]\nname = "demo"\n\n[tool.ruff]\nline-length = 100\n',
    "uv.lock": "version = 1\n",
    "tests/test_demo.py": "def test_demo():\n    assert True\n",
    ".github/workflows/ci.yml": "name: CI\n",
}


def finding_ids(report: QualityReport) -> set[str]:
    return {finding.check_id for finding in report.findings}


def test_empty_project_reports_core_findings_with_severity(context: ServiceContext) -> None:
    report = analyze_project_quality(context)
    severities = {finding.check_id: finding.severity for finding in report.findings}
    assert severities == {
        "readme_present": "medium",
        "tests_present": "high",
        "dependencies_declared": "medium",
        "license_present": "low",
        "gitignore_present": "low",
        "lockfile_present": "info",
        "lint_config_present": "info",
        "ci_config_present": "info",
    }
    assert {"pyproject_valid", "env_file_ignored"} <= set(report.passed_checks)
    assert "not a security audit" in report.disclaimer


def test_well_configured_project_has_no_findings(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, WELL_CONFIGURED_PROJECT)
    report = analyze_project_quality(context)
    assert report.findings == []
    assert len(report.passed_checks) == 10


def test_every_finding_explains_itself_with_evidence(context: ServiceContext) -> None:
    for finding in analyze_project_quality(context).findings:
        assert finding.explanation
        assert finding.recommendation
        assert finding.evidence


def test_malformed_pyproject_is_a_finding_with_parser_evidence(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {"pyproject.toml": "[project\n"})
    finding = next(
        f for f in analyze_project_quality(context).findings if f.check_id == "pyproject_valid"
    )
    assert finding.severity == "medium"
    assert "could not be parsed" in finding.evidence


def test_env_file_without_gitignore_pattern_is_flagged(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {".env": "TOKEN=1\n", ".gitignore": "__pycache__/\n"})
    assert "env_file_ignored" in finding_ids(analyze_project_quality(context))
    write_files(project_root, {".gitignore": "__pycache__/\n.env\n"})
    assert "env_file_ignored" not in finding_ids(analyze_project_quality(context))


def test_nested_test_file_counts_but_tests_inside_virtualenv_do_not(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {".venv/lib/test_vendor.py": ""})
    assert "tests_present" in finding_ids(analyze_project_quality(context))
    write_files(project_root, {"src/pkg/core_test.py": ""})
    assert "tests_present" not in finding_ids(analyze_project_quality(context))


def test_lint_config_detected_from_standalone_file(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {".flake8": "[flake8]\n"})
    assert "lint_config_present" not in finding_ids(analyze_project_quality(context))


def test_presence_checks_do_not_follow_symlinks_out_of_the_root(
    context: ServiceContext, project_root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside-workflows"
    write_files(outside, {"ci.yml": "name: CI\n"})
    (project_root / ".github").mkdir()
    (project_root / ".github" / "workflows").symlink_to(outside, target_is_directory=True)
    assert "ci_config_present" in finding_ids(analyze_project_quality(context))
