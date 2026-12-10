import shutil
import subprocess
from pathlib import Path

import pytest

from devops_mcp import demo


def test_demo_runs_end_to_end_over_stdio_and_cleans_up(tmp_path: Path) -> None:
    lines: list[str] = []
    assert demo.run_demo(write=lines.append) == 0
    output = "\n".join(lines)
    assert "Demo finished: all 9 checks behaved as expected." in output
    assert "UNEXPECTED" not in output
    assert "+    return counts.most_common(n - 1)" in output
    assert "PATH_BLOCKED" in output
    workspace = Path(lines[0].removeprefix("Demo project: ")).parent
    assert not workspace.exists()


def test_demo_keep_leaves_project_for_manual_exploration() -> None:
    lines: list[str] = []
    assert demo.run_demo(keep=True, write=lines.append) == 0
    project = Path(lines[0].removeprefix("Demo project: "))
    try:
        assert (project / ".git").is_dir()
        assert "most_common(n - 1)" in (project / demo.REGRESSION_FILE).read_text()
        assert any("client-config" in line for line in lines)
    finally:
        shutil.rmtree(project.parent)


def test_missing_sample_project_reports_setup_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(demo, "SAMPLE_PROJECT_DIR", tmp_path / "absent")
    lines: list[str] = []
    assert demo.run_demo(write=lines.append) == 2
    assert "PATH_NOT_FOUND" in lines[-1]


def test_bundled_sample_contains_the_line_the_demo_breaks() -> None:
    source = (demo.SAMPLE_PROJECT_DIR / demo.REGRESSION_FILE).read_text()
    assert source.count(demo.REGRESSION_ORIGINAL) == 1


def test_demo_history_is_deterministic_despite_local_junk(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sample = tmp_path / "sample"
    shutil.copytree(demo.SAMPLE_PROJECT_DIR, sample)
    for junk in (".DS_Store", "src/.DS_Store", ".ruff_cache/x", "src/textstats/__pycache__/a.pyc"):
        target = sample / junk
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"junk")
    monkeypatch.setattr(demo, "SAMPLE_PROJECT_DIR", sample)
    project = demo.prepare_workspace(tmp_path / "workspace")
    log = subprocess.run(
        ["git", "log", "--format=%h"], cwd=project, capture_output=True, text=True, check=True
    )
    assert log.stdout.split() == ["2afef8f", "9933201"]
