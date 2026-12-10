import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ContextFactory
from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.test_runner import parse_counts, run_project_tests
from support import write_files

PASSING_TEST = "def test_ok():\n    assert 1 + 1 == 2\n"
FAILING_TEST = "def test_broken():\n    assert 1 + 1 == 3\n"


def expect_code(
    code: ErrorCode,
    context: ServiceContext,
    test_path: str | None = None,
    timeout_seconds: float | None = None,
) -> DevOpsMCPError:
    with pytest.raises(DevOpsMCPError) as captured:
        run_project_tests(context, test_path=test_path, timeout_seconds=timeout_seconds)
    assert captured.value.code is code
    return captured.value


def test_passing_suite_reports_counts_and_subprocess_execution(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {"tests/test_ok.py": PASSING_TEST})
    result = run_project_tests(context)
    assert result.status == "passed"
    assert result.exit_code == 0
    assert result.counts is not None
    assert result.counts.passed == 1
    assert result.executed_subprocess is True
    assert result.command[:3] == ["python", "-m", "pytest"]
    assert result.duration_seconds > 0


def test_failing_suite_reports_failure_details(context: ServiceContext, project_root: Path) -> None:
    write_files(project_root, {"tests/test_ok.py": PASSING_TEST, "tests/test_bad.py": FAILING_TEST})
    result = run_project_tests(context)
    assert result.status == "failed"
    assert result.exit_code == 1
    assert result.counts is not None
    assert (result.counts.passed, result.counts.failed) == (1, 1)
    assert result.summary_line is not None
    assert "1 failed" in result.summary_line
    assert "test_broken" in result.stdout


def test_test_path_limits_the_run_and_is_shown_relative(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {"tests/test_ok.py": PASSING_TEST, "tests/test_bad.py": FAILING_TEST})
    result = run_project_tests(context, test_path="tests/test_ok.py")
    assert result.status == "passed"
    assert result.command[-1] == "tests/test_ok.py"
    assert str(project_root) not in " ".join(result.command)


def test_test_path_outside_root_is_rejected_before_running(context: ServiceContext) -> None:
    expect_code(ErrorCode.PATH_OUTSIDE_ROOT, context, test_path="../elsewhere")


def test_hanging_suite_is_stopped_at_timeout(context: ServiceContext, project_root: Path) -> None:
    write_files(
        project_root,
        {"tests/test_slow.py": "import time\n\ndef test_slow():\n    time.sleep(60)\n"},
    )
    result = run_project_tests(context, timeout_seconds=2)
    assert result.status == "timed_out"
    assert result.exit_code is None
    assert result.duration_seconds < 15


def test_requested_timeout_is_capped_by_configuration(
    make_context: ContextFactory, project_root: Path
) -> None:
    write_files(project_root, {"tests/test_ok.py": PASSING_TEST})
    result = run_project_tests(
        make_context(default_test_timeout_seconds=10, max_test_timeout_seconds=30),
        timeout_seconds=10_000,
    )
    assert result.timeout_seconds == 30


@pytest.mark.parametrize("timeout", [0, -1])
def test_non_positive_timeout_is_rejected(context: ServiceContext, timeout: float) -> None:
    expect_code(ErrorCode.INVALID_ARGUMENT, context, timeout_seconds=timeout)


def test_interpreter_without_pytest_reports_pytest_not_available(
    make_context: ContextFactory, project_root: Path, tmp_path: Path
) -> None:
    venv = tmp_path / "bare-venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    write_files(project_root, {"tests/test_ok.py": PASSING_TEST})
    bare_context = make_context(python_executable=venv / "bin" / "python")
    error = expect_code(ErrorCode.PYTEST_NOT_AVAILABLE, bare_context)
    assert "DEVOPS_MCP_PYTHON_EXECUTABLE" in error.message


def test_project_without_tests_reports_no_tests_collected(context: ServiceContext) -> None:
    assert run_project_tests(context).status == "no_tests_collected"


def test_test_code_cannot_see_server_secrets(
    context: ServiceContext, project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEVOPS_TEST_SECRET", "hunter2")
    write_files(
        project_root,
        {
            "tests/test_env.py": (
                "import os\n\ndef test_env():\n"
                "    assert os.environ.get('DEVOPS_TEST_SECRET') is None\n"
            )
        },
    )
    assert run_project_tests(context).status == "passed"


def test_large_output_is_truncated_keeping_the_summary(
    make_context: ContextFactory, project_root: Path
) -> None:
    write_files(
        project_root,
        {"tests/test_noisy.py": "def test_noisy():\n    print('x' * 5000)\n    assert False\n"},
    )
    result = run_project_tests(make_context(max_process_output_bytes=600))
    assert result.stdout_truncated is True
    assert "1 failed" in result.stdout


def test_run_does_not_write_pytest_cache(context: ServiceContext, project_root: Path) -> None:
    write_files(project_root, {"tests/test_ok.py": PASSING_TEST})
    run_project_tests(context)
    assert not (project_root / ".pytest_cache").exists()


def test_summary_parser_handles_mixed_outcomes() -> None:
    counts = parse_counts("1 failed, 2 passed, 1 skipped, 3 errors in 0.12s")
    assert counts is not None
    assert (counts.failed, counts.passed, counts.skipped, counts.errors) == (1, 2, 1, 3)
    assert parse_counts(None) is None


def test_concurrent_test_runs_are_refused(context: ServiceContext, project_root: Path) -> None:
    write_files(project_root, {"tests/test_ok.py": PASSING_TEST})
    with context.test_run_lock:
        error = expect_code(ErrorCode.TEST_RUN_IN_PROGRESS, context)
    assert "already in progress" in error.message
    assert run_project_tests(context).status == "passed"
