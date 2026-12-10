import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_no_comments.py"


def run_checker(target: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_inline_comment_is_reported_with_line_number(tmp_path: Path) -> None:
    source = tmp_path / "module.py"
    source.write_text("value = 1\nother = 2  # explain\n")
    result = run_checker(tmp_path)
    assert result.returncode == 1
    assert f"{source}:2: comment found: # explain" in result.stdout


def test_hash_inside_strings_and_docstrings_is_not_a_comment(tmp_path: Path) -> None:
    source = tmp_path / "module.py"
    source.write_text('"""Docstring with # symbol."""\nurl = "https://example.test/#anchor"\n')
    result = run_checker(tmp_path)
    assert result.returncode == 0
    assert "No comments found in 1 Python files." in result.stdout


def test_shebang_line_counts_as_comment(tmp_path: Path) -> None:
    source = tmp_path / "tool.py"
    source.write_text("#!/usr/bin/env python\nprint('hi')\n")
    assert run_checker(source).returncode == 1
