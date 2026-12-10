import re

from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.models import PytestCounts, PytestRunResult, PytestStatus
from devops_mcp.services.context import ServiceContext

PYTEST_ARGUMENTS = ("-m", "pytest", "-q", "-rfE", "--color=no", "-p", "no:cacheprovider")
PYTEST_ENVIRONMENT = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"}
SUMMARY_COUNT_PATTERN = re.compile(
    r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b"
)
COUNT_FIELD_BY_LABEL = {"error": "errors", "errors": "errors"}
STATUS_BY_EXIT_CODE: dict[int, PytestStatus] = {
    0: "passed",
    1: "failed",
    2: "interrupted",
    3: "internal_error",
    4: "usage_error",
    5: "no_tests_collected",
}
MISSING_PYTEST_MARKER = "No module named pytest"


def resolve_timeout(context: ServiceContext, requested: float | None) -> float:
    settings = context.settings
    if requested is not None and requested <= 0:
        raise DevOpsMCPError(ErrorCode.INVALID_ARGUMENT, "timeout_seconds must be positive.")
    return min(
        requested or settings.default_test_timeout_seconds, settings.max_test_timeout_seconds
    )


def find_summary_line(stdout: str) -> str | None:
    for line in reversed(stdout.splitlines()):
        stripped = line.strip("= ").strip()
        if SUMMARY_COUNT_PATTERN.search(stripped) or stripped.startswith("no tests ran"):
            return stripped
    return None


def parse_counts(summary_line: str | None) -> PytestCounts | None:
    if summary_line is None:
        return None
    values: dict[str, int] = {}
    for amount, label in SUMMARY_COUNT_PATTERN.findall(summary_line):
        field_name = COUNT_FIELD_BY_LABEL.get(label, label)
        values[field_name] = values.get(field_name, 0) + int(amount)
    return PytestCounts.model_validate(values)


def run_project_tests(
    context: ServiceContext,
    test_path: str | None = None,
    timeout_seconds: float | None = None,
) -> PytestRunResult:
    """Run pytest for the project through the allowlisted Python interpreter."""
    timeout = resolve_timeout(context, timeout_seconds)
    arguments = list(PYTEST_ARGUMENTS)
    display_command = ["python", *PYTEST_ARGUMENTS]
    if test_path is not None:
        target = context.guard.resolve(test_path)
        arguments.append(str(target))
        display_command.append(context.guard.relative(target))
    if not context.test_run_lock.acquire(blocking=False):
        raise DevOpsMCPError(
            ErrorCode.TEST_RUN_IN_PROGRESS,
            "Another test run is already in progress; wait for it to finish.",
        )
    try:
        result = context.runner.run(
            "python",
            arguments,
            cwd=context.guard.root,
            timeout_seconds=timeout,
            capture_limit_bytes=context.settings.max_process_output_bytes,
            keep="tail",
            environment_overrides=PYTEST_ENVIRONMENT,
        )
    finally:
        context.test_run_lock.release()
    if (
        not result.timed_out
        and result.exit_code == 1
        and MISSING_PYTEST_MARKER in result.stderr.text
    ):
        raise DevOpsMCPError(
            ErrorCode.PYTEST_NOT_AVAILABLE,
            "pytest is not installed for the configured Python interpreter. Install it in the "
            "project environment or set DEVOPS_MCP_PYTHON_EXECUTABLE to one that has it.",
        )
    if result.timed_out or result.exit_code is None:
        status: PytestStatus = "timed_out"
    else:
        status = STATUS_BY_EXIT_CODE.get(result.exit_code, "internal_error")
    stdout, stderr = result.stdout, result.stderr
    summary_line = find_summary_line(stdout.text)
    return PytestRunResult(
        command=display_command,
        status=status,
        exit_code=result.exit_code,
        duration_seconds=result.duration_seconds,
        timeout_seconds=timeout,
        counts=parse_counts(summary_line),
        summary_line=summary_line,
        stdout=stdout.text,
        stderr=stderr.text,
        stdout_truncated=stdout.truncated,
        stderr_truncated=stderr.truncated,
    )
