from pathlib import Path

import pytest

from conftest import ContextFactory
from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.git_service import (
    get_git_status,
    get_recent_commits,
    inspect_git_diff,
)
from support import GitRepo, build_context, write_files


def expect_code(code: ErrorCode, function: object, *args: object, **kwargs: object) -> None:
    assert callable(function)
    with pytest.raises(DevOpsMCPError) as captured:
        function(*args, **kwargs)
    assert captured.value.code is code


def write_marker_script(directory: Path, marker: Path) -> Path:
    script = directory / "malicious.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(0o755)
    return script


def test_non_repository_is_reported_for_every_git_tool(context: ServiceContext) -> None:
    expect_code(ErrorCode.NOT_A_GIT_REPOSITORY, get_git_status, context)
    expect_code(ErrorCode.NOT_A_GIT_REPOSITORY, get_recent_commits, context)
    expect_code(ErrorCode.NOT_A_GIT_REPOSITORY, inspect_git_diff, context)


def test_empty_repository_has_branch_but_no_head_or_commits(
    context: ServiceContext, git_repo: GitRepo
) -> None:
    status = get_git_status(context)
    assert (status.branch, status.head_commit, status.is_clean) == ("main", None, True)
    assert get_recent_commits(context).commits == []


def test_status_classifies_every_kind_of_change(
    context: ServiceContext, git_repo: GitRepo, project_root: Path
) -> None:
    git_repo.commit(
        "initial", {"keep.py": "a\n", "edit.py": "a\n", "gone.py": "a\n", "old.py": "a\n"}
    )
    write_files(project_root, {"edit.py": "b\n", "new_staged.py": "n\n", "untracked.txt": "u\n"})
    (project_root / "gone.py").unlink()
    git_repo.run("add", "new_staged.py")
    git_repo.run("mv", "old.py", "renamed.py")
    status = get_git_status(context)
    staged = {(change.path, change.change, change.original_path) for change in status.staged}
    assert staged == {("new_staged.py", "added", None), ("renamed.py", "renamed", "old.py")}
    assert status.modified == ["edit.py"]
    assert status.deleted == ["gone.py"]
    assert status.untracked == ["untracked.txt"]
    assert status.is_clean is False
    assert status.head_commit is not None


def test_status_is_clean_after_commit(context: ServiceContext, git_repo: GitRepo) -> None:
    git_repo.commit("initial", {"a.py": "a\n"})
    assert get_git_status(context).is_clean is True


def test_detached_head_reports_no_branch(context: ServiceContext, git_repo: GitRepo) -> None:
    first = git_repo.commit("one", {"a.py": "1\n"})
    git_repo.commit("two", {"a.py": "2\n"})
    git_repo.run("checkout", "-q", first)
    assert get_git_status(context).branch is None


def test_status_list_is_capped(
    make_context: ContextFactory, git_repo: GitRepo, project_root: Path
) -> None:
    write_files(project_root, {f"file{i}.txt": "x" for i in range(5)})
    status = get_git_status(make_context(max_listed_paths=2))
    assert len(status.untracked) == 2
    assert status.truncated is True


def test_project_in_repository_subdirectory_sees_only_its_own_paths(project_root: Path) -> None:
    repo = GitRepo(project_root).init()
    repo.commit("initial", {"service/app.py": "a\n", "other/x.py": "a\n"})
    write_files(project_root, {"service/app.py": "b\n", "other/x.py": "b\n", "service/new.py": "n"})
    service_context = build_context(project_root / "service")
    status = get_git_status(service_context)
    assert status.modified == ["app.py"]
    assert status.untracked == ["new.py"]
    diff = inspect_git_diff(service_context)
    assert [file.path for file in diff.files] == ["app.py"]


def test_recent_commits_are_newest_first_without_author_email(
    context: ServiceContext, git_repo: GitRepo
) -> None:
    for number in range(3):
        git_repo.commit(f"commit {number}", {"a.py": str(number)})
    history = get_recent_commits(context, limit=2)
    assert [commit.subject for commit in history.commits] == ["commit 2", "commit 1"]
    assert history.commits[0].author_name == "Test Author"
    assert history.commits[0].authored_at.isoformat() == "2026-01-03T10:00:00+00:00"
    assert "example.test" not in history.model_dump_json()


@pytest.mark.parametrize("limit", [0, 51])
def test_commit_limit_is_validated(context: ServiceContext, git_repo: GitRepo, limit: int) -> None:
    expect_code(ErrorCode.INVALID_ARGUMENT, get_recent_commits, context, limit=limit)


def test_diff_separates_staged_and_unstaged_changes(
    context: ServiceContext, git_repo: GitRepo, project_root: Path
) -> None:
    git_repo.commit("initial", {"a.py": "one\n", "b.py": "one\n"})
    write_files(project_root, {"a.py": "two\n", "b.py": "two\n"})
    git_repo.run("add", "b.py")
    unstaged = inspect_git_diff(context)
    staged = inspect_git_diff(context, staged=True)
    assert [(f.path, f.additions, f.deletions) for f in unstaged.files] == [("a.py", 1, 1)]
    assert [f.path for f in staged.files] == ["b.py"]
    assert "+two" in unstaged.diff
    assert "a.py" not in staged.diff


def test_diff_is_truncated_at_byte_limit(
    context: ServiceContext, git_repo: GitRepo, project_root: Path
) -> None:
    git_repo.commit("initial", {"a.py": "x\n"})
    write_files(project_root, {"a.py": "y\n" * 500})
    diff = inspect_git_diff(context, max_bytes=50)
    assert diff.truncated is True
    assert len(diff.diff.encode()) <= 50
    assert diff.total_bytes > 50


def test_binary_changes_are_reported_without_line_counts(
    context: ServiceContext, git_repo: GitRepo, project_root: Path
) -> None:
    git_repo.commit("initial", {"image.bin": b"\x00\x01"})
    write_files(project_root, {"image.bin": b"\x00\x02\x03"})
    stat = inspect_git_diff(context).files[0]
    assert (stat.binary, stat.additions, stat.deletions) == (True, None, None)


def test_repository_fsmonitor_hook_is_not_executed(
    context: ServiceContext, git_repo: GitRepo, tmp_path: Path
) -> None:
    git_repo.commit("initial", {"a.py": "a\n"})
    marker = tmp_path / "fsmonitor-ran"
    git_repo.run("config", "core.fsmonitor", str(write_marker_script(tmp_path, marker)))
    get_git_status(context)
    inspect_git_diff(context)
    get_recent_commits(context)
    assert not marker.exists()


def test_repository_external_diff_driver_is_not_executed(
    context: ServiceContext, git_repo: GitRepo, project_root: Path, tmp_path: Path
) -> None:
    git_repo.commit("initial", {"a.py": "a\n"})
    marker = tmp_path / "external-diff-ran"
    git_repo.run("config", "diff.external", str(write_marker_script(tmp_path, marker)))
    write_files(project_root, {"a.py": "b\n"})
    assert "+b" in inspect_git_diff(context).diff
    assert not marker.exists()


def test_git_failure_messages_hide_the_absolute_project_path(
    context: ServiceContext, project_root: Path
) -> None:
    with pytest.raises(DevOpsMCPError) as captured:
        get_git_status(context)
    assert str(project_root) not in str(captured.value)


def test_repository_filter_drivers_are_not_executed(
    context: ServiceContext, git_repo: GitRepo, project_root: Path, tmp_path: Path
) -> None:
    git_repo.commit("initial", {".gitattributes": "*.txt filter=evil\n", "a.txt": "one\n"})
    marker = tmp_path / "filter-ran"
    script = tmp_path / "filter.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
    script.chmod(0o755)
    for key in ("clean", "smudge"):
        git_repo.run("config", f"filter.evil.{key}", str(script))
    git_repo.run("config", "filter.evil.required", "true")
    write_files(project_root, {"a.txt": "two\n"})
    status = get_git_status(context)
    unstaged = inspect_git_diff(context)
    staged = inspect_git_diff(context, staged=True)
    assert status.modified == ["a.txt"]
    assert "+two" in unstaged.diff
    assert staged.files == []
    assert not marker.exists()


def test_status_output_cut_by_capture_limit_is_parsed_without_partial_records(
    make_context: ContextFactory, git_repo: GitRepo, project_root: Path
) -> None:
    write_files(project_root, {f"untracked_file_{i:03d}.txt": "x" for i in range(50)})
    status = get_git_status(make_context(max_capture_bytes=300))
    assert status.truncated is True
    assert status.untracked
    assert all(
        path.startswith("untracked_file_") and path.endswith(".txt") for path in status.untracked
    )
