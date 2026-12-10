import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatch
from typing import Any

from devops_mcp.errors import DevOpsMCPError
from devops_mcp.models import QualityFinding, QualityReport, Severity
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.filesystem import SEARCH_MAX_DEPTH, WalkStats, load_text_file, walk_project

QUALITY_DISCLAIMER = (
    "Heuristic checks of project layout and configuration files. This is not a security audit, "
    "static analysis, or proof of code quality."
)
LINT_TOOL_TABLES = ("ruff", "black", "flake8", "pylint", "isort", "mypy")
LINT_CONFIG_FILES = ("ruff.toml", ".ruff.toml", ".flake8", ".pylintrc", "mypy.ini", ".mypy.ini")
LOCK_FILES = ("uv.lock", "poetry.lock", "Pipfile.lock", "pdm.lock")
DEPENDENCY_FILE_PATTERNS = (
    "pyproject.toml",
    "requirements*.txt",
    "setup.py",
    "setup.cfg",
    "Pipfile",
)
CI_CONFIG_PATHS = (".gitlab-ci.yml", ".circleci/config.yml", "azure-pipelines.yml", "Jenkinsfile")
TEST_FILE_PATTERNS = ("test_*.py", "*_test.py")


@dataclass(frozen=True)
class CheckOutcome:
    passed: bool
    evidence: str


@dataclass(frozen=True)
class QualityCheck:
    check_id: str
    severity: Severity
    title: str
    explanation: str
    recommendation: str
    evaluate: Callable[[ServiceContext], CheckOutcome]


def root_names(context: ServiceContext) -> list[str]:
    return sorted(path.name for path in context.guard.root.iterdir())


def first_matching(names: list[str], patterns: tuple[str, ...]) -> str | None:
    return next((name for name in names if any(fnmatch(name, p) for p in patterns)), None)


def presence_check(
    patterns: tuple[str, ...], description: str
) -> Callable[[ServiceContext], CheckOutcome]:
    def evaluate(context: ServiceContext) -> CheckOutcome:
        found = first_matching(root_names(context), patterns)
        if found:
            return CheckOutcome(True, f"Found {found} at the project root.")
        return CheckOutcome(False, f"No {description} found at the project root.")

    return evaluate


def load_pyproject(context: ServiceContext) -> dict[str, Any] | None:
    if not context.guard.exists_inside("pyproject.toml"):
        return None
    text = load_text_file(context, context.guard.resolve("pyproject.toml"))
    return tomllib.loads(text)


def check_pyproject_valid(context: ServiceContext) -> CheckOutcome:
    try:
        document = load_pyproject(context)
    except (DevOpsMCPError, tomllib.TOMLDecodeError) as error:
        return CheckOutcome(False, f"pyproject.toml could not be parsed: {error}")
    if document is None:
        return CheckOutcome(True, "No pyproject.toml present, so there is nothing to validate.")
    return CheckOutcome(True, "pyproject.toml parsed as valid TOML.")


def check_tests_present(context: ServiceContext) -> CheckOutcome:
    stats = WalkStats()
    for entry in walk_project(context, context.guard.root, SEARCH_MAX_DEPTH, stats):
        if entry.kind == "directory" and entry.path.name in {"tests", "test"}:
            return CheckOutcome(True, f"Found test directory {context.guard.relative(entry.path)}.")
        if entry.kind == "file" and any(fnmatch(entry.path.name, p) for p in TEST_FILE_PATTERNS):
            return CheckOutcome(True, f"Found test file {context.guard.relative(entry.path)}.")
    suffix = " The scan stopped at a configured limit." if stats.truncated else ""
    return CheckOutcome(
        False, f"No tests/ directory and no test_*.py or *_test.py files were found.{suffix}"
    )


def check_lint_config(context: ServiceContext) -> CheckOutcome:
    names = root_names(context)
    config_file = first_matching(names, LINT_CONFIG_FILES)
    if config_file:
        return CheckOutcome(True, f"Found {config_file}.")
    try:
        document = load_pyproject(context) or {}
    except (DevOpsMCPError, tomllib.TOMLDecodeError):
        document = {}
    tool_table = document.get("tool", {})
    configured = [tool for tool in LINT_TOOL_TABLES if tool in tool_table]
    if configured:
        return CheckOutcome(True, f"pyproject.toml configures: {', '.join(configured)}.")
    return CheckOutcome(False, "No lint, format, or type-check configuration was found.")


def check_ci_config(context: ServiceContext) -> CheckOutcome:
    workflows = context.guard.root / ".github" / "workflows"
    if context.guard.exists_inside(".github/workflows") and any(workflows.glob("*.y*ml")):
        return CheckOutcome(True, "Found GitHub Actions workflows in .github/workflows.")
    found = next((path for path in CI_CONFIG_PATHS if context.guard.exists_inside(path)), None)
    if found:
        return CheckOutcome(True, f"Found {found}.")
    return CheckOutcome(False, "No CI configuration was found.")


def check_env_file_ignored(context: ServiceContext) -> CheckOutcome:
    if not context.guard.exists_inside(".env"):
        return CheckOutcome(True, "No .env file at the project root.")
    try:
        gitignore = load_text_file(context, context.guard.resolve(".gitignore"))
    except DevOpsMCPError:
        return CheckOutcome(False, ".env exists and no readable .gitignore was found.")
    patterns = {line.strip() for line in gitignore.splitlines()}
    if patterns & {".env", ".env*", "*.env", "/.env"}:
        return CheckOutcome(True, ".env exists and .gitignore contains a matching pattern.")
    return CheckOutcome(False, ".env exists but .gitignore has no obvious pattern for it.")


QUALITY_CHECKS: tuple[QualityCheck, ...] = (
    QualityCheck(
        "readme_present",
        "medium",
        "README is missing",
        "A README is the entry point for anyone evaluating or using the project.",
        "Add a README describing purpose, setup, and usage.",
        presence_check(("README*",), "README file"),
    ),
    QualityCheck(
        "tests_present",
        "high",
        "No automated tests found",
        "Without tests, regressions are only discovered manually.",
        "Add a tests/ directory with pytest tests for core behavior.",
        check_tests_present,
    ),
    QualityCheck(
        "dependencies_declared",
        "medium",
        "No dependency declaration found",
        "Undeclared dependencies make the project hard to install reproducibly.",
        "Declare dependencies in pyproject.toml (PEP 621) or requirements.txt.",
        presence_check(DEPENDENCY_FILE_PATTERNS, "dependency declaration file"),
    ),
    QualityCheck(
        "pyproject_valid",
        "medium",
        "pyproject.toml is not valid TOML",
        "Build tools and installers cannot read a malformed pyproject.toml.",
        "Fix the TOML syntax error reported in the evidence.",
        check_pyproject_valid,
    ),
    QualityCheck(
        "env_file_ignored",
        "low",
        ".env file may not be ignored by Git",
        ".env files commonly hold credentials that should never be committed.",
        "Add .env to .gitignore and confirm it was never committed.",
        check_env_file_ignored,
    ),
    QualityCheck(
        "license_present",
        "low",
        "LICENSE is missing",
        "Without a license, others have no clear right to use or contribute to the code.",
        "Add a LICENSE file, for example MIT or Apache-2.0.",
        presence_check(("LICENSE*", "LICENCE*", "COPYING*"), "license file"),
    ),
    QualityCheck(
        "gitignore_present",
        "low",
        ".gitignore is missing",
        "Without .gitignore, caches, virtual environments, and secrets are easy to commit.",
        "Add a .gitignore suited to the project's language.",
        presence_check((".gitignore",), ".gitignore file"),
    ),
    QualityCheck(
        "lockfile_present",
        "info",
        "No dependency lockfile found",
        "A lockfile pins exact versions so installs are reproducible across machines.",
        "Generate a lockfile, for example with uv lock.",
        presence_check(LOCK_FILES, "lockfile"),
    ),
    QualityCheck(
        "lint_config_present",
        "info",
        "No lint or format configuration found",
        "Automated linting keeps style consistent and catches simple bugs early.",
        "Configure a linter such as Ruff in pyproject.toml.",
        check_lint_config,
    ),
    QualityCheck(
        "ci_config_present",
        "info",
        "No CI configuration found",
        "Continuous integration runs tests on every change, not only on a developer machine.",
        "Add a CI workflow that runs linting and tests.",
        check_ci_config,
    ),
)


def analyze_project_quality(context: ServiceContext) -> QualityReport:
    findings: list[QualityFinding] = []
    passed: list[str] = []
    for check in QUALITY_CHECKS:
        outcome = check.evaluate(context)
        if outcome.passed:
            passed.append(check.check_id)
            continue
        findings.append(
            QualityFinding(
                check_id=check.check_id,
                severity=check.severity,
                title=check.title,
                explanation=check.explanation,
                recommendation=check.recommendation,
                evidence=outcome.evidence,
            )
        )
    return QualityReport(findings=findings, passed_checks=passed, disclaimer=QUALITY_DISCLAIMER)
